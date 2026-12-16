---
date: 2026-12-12
type: added
impact: high
title: Choose images for reports
---
Attach files to an order, caption each image and choose which pictures to send for independent review and release. Withdrawing a picture keeps it out of later reports; versions already released keep it.

## Technical notes

Run `python manage.py migrate`. Once an order has a file, the image migrations cannot be reversed.
The database keeps originals, smaller copies for review and the pictures in each released report.
Reports with pictures use JSON schema `vl.report-data/5` for their captions. The results CSV and
previous releases keep their formats.
