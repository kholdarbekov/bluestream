"""Removing a person from staff (spec 2026-12-16).

One job per module. Import the module you need: this package re-exports nothing.

* ``holdings`` — what the person still holds (§5.2, §5.3). Read only.
* ``former`` — who is former staff, the refusal other doors give them (§5.8), and the return's own (§5.9). Read only.
* ``locks`` — every row a removal writes, locked without waiting (§6.3).
* ``service`` — who may remove a person and who may bring one back (§5.1), the removal's preview (§6.6), the removal
  itself (§6.3), the return (§5.9) and the list of former staff (§5.8).
"""
