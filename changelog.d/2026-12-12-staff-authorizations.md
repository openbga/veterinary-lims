---
date: 2026-12-12
type: added
impact: high
title: Authorize staff to enter and review results
area: Staff authorizations
link: authorizations:register
---
Supervisors and administrators can record who may enter or review results for a section
or test. Each person needs a current grant for that work. Official tests also require the
person's current proficiency certification. The Technologist dashboard puts authorized
work first. Supervisors can see which records end soon and change the notice period.

## Technical notes

Stop older writers. Apply authorizations 0001 with `python manage.py migrate`. The migration
grants no access. Limit the new release to managers while they record grants and certifications
in Staff authorizations. Run `python manage.py check_authorizations` and resolve gaps for active
tests and outstanding orders before reopening entry and review. Keep all writers on this
release or later. Existing results, reviews and released reports keep their history.
