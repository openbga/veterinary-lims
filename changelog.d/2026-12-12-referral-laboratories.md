---
date: 2026-12-12
type: added
impact: high
title: Track referrals to other laboratories
area: Send-outs
link: referrals:list
---
Follow referred orders through shipment and receipt, then release results with the performing laboratory’s name.

## Technical notes

Run `python manage.py migrate` before serving requests. The referrals migration adds the
laboratory register and source history. Existing orders and report copies stay unchanged.
Reversal is refused after a referral laboratory has been recorded.
