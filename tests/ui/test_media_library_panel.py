from pathlib import Path

import pytest
from conftest import wait_for_environment, write_media

from creative_studio.core.media import MediaStatus, MediaType
from creative_studio.core.media_query import SortKey
from creative_studio.storage.disk_space import GB, DiskSpace
from creative_studio.ui.panels.media_library_panel import (
    PAGE_EMPTY,
    PAGE_GRID,
    PAGE_LIST,
    PAGE_NO_PROJECT,
    MediaLibraryPanel,
)

pytestmark = pytest.mark.ui


@pytest.fixture
def setup(qtbot, make_context, tmp_path):
    ctx = make_context()
    wait_for_environment(ctx)
    panel = MediaLibraryPanel(ctx)
    qtbot.addWidget(panel)
    panel.resize(700, 600)
    panel.show()
    panel.answers = []                                  # queued answers for _ask
    panel.messages = []
    panel._ask = lambda title, text: (panel.messages.append(text), panel.answers.pop(0))[1]
    panel._warn = lambda title, text: panel.messages.append(text)
    panel._info = lambda title, text: panel.messages.append(text)
    yield ctx, panel, tmp_path
    panel.detach()


def import_and_wait(qtbot, ctx, panel, paths, expected):
    with qtbot.waitSignal(panel.import_finished, timeout=10000):
        panel.import_paths(paths)
    qtbot.waitUntil(lambda: panel.model.rowCount() == expected, timeout=5000)


@pytest.fixture
def loaded(setup, qtbot):
    ctx, panel, tmp_path = setup
    ctx.projects.create(tmp_path / "p", "P")
    src = tmp_path / "media"
    files = [write_media(src, n) for n in ("b-video.mp4", "a-photo.jpg", "c-song.mp3", "d-video.mov")]
    import_and_wait(qtbot, ctx, panel, files, 4)
    return ctx, panel, src


def names(panel):
    return [i.filename for i in panel.model.items()]


def test_pages_follow_project_state(setup, qtbot):
    ctx, panel, tmp_path = setup
    assert panel.pages.currentIndex() == PAGE_NO_PROJECT
    assert not panel.controls.isEnabled()
    ctx.projects.create(tmp_path / "p", "P")
    qtbot.waitUntil(lambda: panel.pages.currentIndex() == PAGE_EMPTY)
    assert panel.controls.isEnabled()


def test_import_shows_items_with_details(loaded):
    ctx, panel, _ = loaded
    assert panel.pages.currentIndex() == PAGE_GRID
    assert names(panel) == ["a-photo.jpg", "b-video.mp4", "c-song.mp3", "d-video.mov"]
    row = names(panel).index("b-video.mp4")
    cells = [panel.model.index(row, c).data() for c in range(panel.model.columnCount())]
    assert cells[:6] == ["b-video.mp4", "OK", "Video", "0:12", "1920×1080", "30 fps"]
    assert cells[6].endswith("KB") or cells[6].endswith("B")
    assert not panel.model.index(row, 0).data(1).isNull()   # DecorationRole: thumbnail icon
    assert "4 items" in panel.footer.text()


def test_search_type_filter_and_sort(loaded):
    _, panel, _ = loaded
    panel.search.setText("video")
    assert names(panel) == ["b-video.mp4", "d-video.mov"]
    panel.search.clear()
    panel.type_filter.setCurrentIndex(panel.type_filter.findData(MediaType.AUDIO))
    assert names(panel) == ["c-song.mp3"]
    assert "1 of 4 items" in panel.footer.text()
    panel.type_filter.setCurrentIndex(0)
    panel.sort_key.setCurrentIndex(panel.sort_key.findData(SortKey.DURATION))
    panel.sort_desc.setChecked(True)
    assert names(panel)[0] == "c-song.mp3"


def test_list_view_toggle_and_header_sort(loaded):
    _, panel, _ = loaded
    panel.view_toggle.setChecked(True)
    assert panel.pages.currentIndex() == PAGE_LIST
    panel._on_header_clicked(2)                       # Type column
    assert panel.sort_key.currentData() is SortKey.TYPE
    assert names(panel)[0] == "c-song.mp3"            # "audio" sorts first
    panel._on_header_clicked(2)                       # same column again -> descending
    assert panel.sort_desc.isChecked()


def test_categorise_and_filter_by_category(loaded):
    ctx, panel, _ = loaded
    panel.select_ids([i.id for i in panel.model.items() if "video" in i.filename])
    assert len(panel.selected_ids()) == 2
    panel.set_category("Promo")
    index = panel.category_filter.findData("Promo")
    assert index > 0
    panel.category_filter.setCurrentIndex(index)
    assert names(panel) == ["b-video.mp4", "d-video.mov"]
    assert ctx.projects.is_dirty


def test_selection_survives_refresh(loaded):
    _, panel, _ = loaded
    target = panel.model.items()[1].id
    panel.select_ids([target])
    panel.refresh()
    assert panel.selected_ids() == [target]


def test_remove_asks_and_keeps_original(loaded):
    ctx, panel, src = loaded
    panel.select_ids([panel.model.items()[0].id])
    panel.answers = [False]
    panel.remove_selected()
    assert len(ctx.media.items()) == 4
    assert "will NOT be deleted" in panel.messages[-1]
    panel.answers = [True]
    panel.remove_selected()
    assert len(ctx.media.items()) == 3
    assert (src / "a-photo.jpg").is_file()


def test_missing_files_flagged_and_filterable(loaded, qtbot):
    ctx, panel, src = loaded
    (src / "b-video.mp4").unlink()
    panel.recheck()
    qtbot.waitUntil(lambda: any(i.status is MediaStatus.MISSING for i in ctx.media.items()), timeout=5000)
    qtbot.waitUntil(lambda: "1 missing" in panel.footer.text(), timeout=5000)
    assert not panel.find_missing_button.isHidden()
    panel.problems_only.setChecked(True)
    assert names(panel) == ["b-video.mp4"]
    row = 0
    assert panel.model.index(row, 1).data() == "Missing"
    assert "Relink" in panel.model.index(row, 0).data(3)   # ToolTipRole


def test_relink_different_file_asks_for_confirmation(loaded, qtbot, tmp_path):
    ctx, panel, src = loaded
    item = next(i for i in ctx.media.items() if i.filename == "a-photo.jpg")
    replacement = write_media(tmp_path / "other", "new.jpg")
    panel.answers = [True]
    panel.relink(item.id, replacement)
    qtbot.waitUntil(lambda: Path(ctx.media.items()[0].path) == replacement.resolve()
                    or any(Path(i.path) == replacement.resolve() for i in ctx.media.items()), timeout=5000)
    assert any("not the same as the original" in m for m in panel.messages)


def test_import_failures_are_reported(setup, qtbot):
    ctx, panel, tmp_path = setup
    ctx.projects.create(tmp_path / "p", "P")
    bad = write_media(tmp_path / "m", "bad.mp4", b"BROKEN")
    good = write_media(tmp_path / "m", "good.mp4")
    import_and_wait(qtbot, ctx, panel, [bad, good], 1)
    qtbot.waitUntil(lambda: any("could not be imported" in m for m in panel.messages), timeout=5000)
    assert "bad.mp4" in panel.messages[-1]


def test_low_disk_space_asks_before_import(setup, monkeypatch):
    ctx, panel, tmp_path = setup
    ctx.projects.create(tmp_path / "p", "P")
    monkeypatch.setattr(ctx.media, "disk_space", lambda: DiskSpace(tmp_path, int(0.5 * GB), 100 * GB))
    submitted = []
    monkeypatch.setattr(ctx.media, "import_paths", lambda paths: submitted.append(paths))
    panel.answers = [False]
    panel.import_paths([write_media(tmp_path / "m", "a.mp4")])
    assert submitted == [] and "Low" not in panel.messages[-1] and "0.5 GB free" in panel.messages[-1]
