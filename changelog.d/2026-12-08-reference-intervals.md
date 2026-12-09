---
date: 2026-12-08
type: added
impact: high
title: Keep reference intervals by species, sex, age and breed
area: Reference intervals
link: catalog:interval-list
---
A new page under Reference data. Reference intervals keeps the laboratory's intervals for numeric
components: a species and, where the laboratory has a separate interval, a sex, an age range and a
breed, with a low limit, a high limit or both exactly as typed, in the component's unit, the source
as the laboratory writes it, the first day in use and an optional end. Male and Female include
castrated and spayed animals. The most specific interval that matches an animal applies: one for
its breed first, then one with an age range, then by sex; an animal whose sex, age or breed is not
known gets an interval that leaves it open. Two intervals that would apply to the same animal on the
same day equally are refused when saved. Which interval applies shows, for a test's components, the
interval that applies to a species, sex, age and breed on a day. Only the source and the end change,
each with a reason, and an interval is ended, never deleted. If a component's unit, or the way
that unit is written, changes while the add form is open, nothing is saved, what was typed is
kept, and the form says what the unit is now. A component's unit no longer changes
while one of its intervals has not ended. Laboratory supervisors and administrators keep the
intervals; every staff role reads them. The product ships none; the demonstration's are invented and
marked as demonstration values wherever they are shown.

## Technical notes

Migration `catalog.0005_reference_intervals` adds the table and requires a source containing at least one
non-whitespace character on every database write. Unapplying it, or
`catalog.0006_reference_interval_rules`, is refused while any interval, or any audit event of one,
exists; each reverse first locks the tables it checks, so it waits for a transaction still writing
an interval and then sees it, and a refused unapply leaves the table and its rules in place.
Migration `catalog.0006_reference_interval_rules` adds
database triggers that refuse a change of an interval's id, what it applies to, its limits as typed,
its unit, first day or demonstration mark, the removal of an end, and any deletion; refuse an
interval of a component that is not numeric, in another unit, or with a breed of another species;
refuse two intervals that would match a subject equally, holding the component's row; refuse a
change of a component's unit while one of its intervals has no end, or an end later than the UTC
date's yesterday; refuse an end set before the UTC date's yesterday and a change to an end on its
tomorrow or earlier (the database reads the UTC date, which no session's time zone moves, so these
may refuse for up to a day what the application allows); refuse a save of an interval, or a change
of a component's unit, at an isolation stricter than READ COMMITTED; and
check that limits and ages are finite and a limit's digits. They
change no existing row. `setup_lab` loads no intervals. The demonstration seed adds them to the
blood count and chemistry profile; an existing demonstration shows them after its next reset, or
after `seed_demo` on a database that has no intervals yet; there the seed leaves out any interval
the laboratory's own changes refuse (a retired component, species or breed, a component now in
another unit than the one the demonstration's limits are written for, a conflict with its own
interval), changes nothing the laboratory changed, and says how many it left out.
