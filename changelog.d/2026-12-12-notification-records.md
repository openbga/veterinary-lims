---
date: 2026-12-12
type: added
impact: high
title: Track matches without a notification
area: Notification records
link: conditions:match-list
---
Supervisors and administrators can check matches against the laboratory’s list and record notifications already made through its own channels.

## Technical notes

Apply the conditions migration and update every process that accepts reviews before publishing the first condition. The list starts empty. Earlier reviews are unchanged. The migration refuses reversal while records or their audit history exist. No messages are sent.
