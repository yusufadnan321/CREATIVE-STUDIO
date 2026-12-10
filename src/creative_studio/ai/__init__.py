"""Optional AI integration (Phase 7).

Provider-neutral interface (:mod:`ai.base`), one adapter per provider
(:mod:`ai.adapters`), a registry so providers and tasks can be added without
touching the editing engine (:mod:`ai.registry`, :mod:`ai.tasks`), and the consent
model (:mod:`ai.consent`). Nothing here is needed for editing or rendering, and no
request is ever sent without the user's approval of exactly what will be sent.
"""
