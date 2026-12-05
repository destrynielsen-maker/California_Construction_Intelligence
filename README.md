# California Construction Intelligence

The first collector covers San Diego. City of San Diego issued detached single-family buildings (BC code 1010) with explicit new dwelling scope in the regular Building Construction project lane. Includes source-confirmed post-issuance inspection and closure status with an official issue date. Excludes accessory-only, remodel, final-only, as-built, standalone trade, other building-code categories, and master-plan approvals.

- [Dashboard](https://destrynielsen-maker.github.io/California_Construction_Intelligence/)
- [Permit JSON](https://destrynielsen-maker.github.io/California_Construction_Intelligence/data/permits.json)
- [Permit CSV](https://destrynielsen-maker.github.io/California_Construction_Intelligence/data/permits.csv)
- [Source health](https://destrynielsen-maker.github.io/California_Construction_Intelligence/data/sources.json)
- [Source health CSV](https://destrynielsen-maker.github.io/California_Construction_Intelligence/data/source-health.csv)
- [New construction RSS](https://destrynielsen-maker.github.io/California_Construction_Intelligence/feeds/new-construction.xml)

Read source health for the latest official issue date, last collection attempt, and last successful refresh. The dashboard shows issuer-level coverage. Stable identities use state, issuing jurisdiction, and the official permit number.

Pull requests run read-only source checks. Production runs persist retained data and report collection failures without clearing history.
