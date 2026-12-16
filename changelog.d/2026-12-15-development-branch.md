---
date: 2026-12-15
type: changed
impact: medium
title: Use the main branch for installations
---
The default branch on GitHub is now `develop` for work in progress. The Docker trial
and both Render Blueprints continue to use `main`.

## Technical notes

For a new installation, clone with `--branch main`. Existing deployments that track
`main` need no change.
