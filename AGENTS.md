# OpenBGA Veterinary LIMS

Start with [Contributing](CONTRIBUTING.md), the [product scope](docs/product.md),
the [architecture](docs/architecture.md) and the source and tests for the change.
One deployment serves one laboratory and its client organizations.

Branch from `develop` and target it for new changes. Promote reviewed `develop` to `main` for releases.
The public demonstration follows `develop` on both its Render services, deployed automatically
once the commit's GitHub checks pass. That is set on the services; `render.yaml` and
`render.demo.yaml` stay on `main` for laboratories.

1. Document the behaviour a laboratory can rely on. Use synthetic examples: invented laboratories,
   clients, people, animals and results. The deploying laboratory sets its own policies; never say
   or imply that the software makes a laboratory accredited, compliant or validated. Retain the
   project name, licence and notices.
2. Use the existing Django and PostgreSQL conventions. Keep policy in the domain code and
   interface behaviour in views, forms and templates.
3. Keep history attributable and append-only. Corrections record a reason. Use Decimal and
   PostgreSQL numeric for quantities that require exact values.
4. Authorize each server-side read and mutation, including role, capability, organization
   and site scope. Recheck concurrent changes and commit mutations with their audit events.
5. Follow the [interface standards](docs/ui-standards.md) for accessible pages at phone and
   desktop widths. Preserve input and keyboard focus, and handle validation and empty states.
6. Keep secrets, operational logs, uploads, dumps and real laboratory records out of Git.
7. Coordinate changes to shared files, migrations and lockfiles. Preserve other contributors'
   work and keep pull requests focused.
8. Use the repository’s [contributor guides](.agents/skills/) when changing pages, their
   operator help, the changelog or release checks.
9. Follow the verification commands in CONTRIBUTING.md. Use PostgreSQL for authorization,
   concurrency and history tests. Collect static assets before template and browser tests.
   Run the affected tests and journeys locally. Record the commit, commands and results
   for review. For workflow-only edits, check the YAML and relevant workflow tests.
   On `develop`, GitHub runs security scans and, on each push, a short deploy check. Reserve
   full GitHub suites for releases.
10. Update the affected operator help under docs/pages/ when a field, action, permission or
    workflow changes. Record observable changes in changelog.d/ and regenerate CHANGELOG.md.
