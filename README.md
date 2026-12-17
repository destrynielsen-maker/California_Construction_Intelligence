# California Construction Intelligence

The first collector covers San Diego. City of San Diego issued detached single-family buildings (BC code 1010) with explicit new dwelling scope in the regular Building Construction project lane. Includes source-confirmed post-issuance inspection and closure status with an official issue date. Excludes accessory-only, remodel, final-only, as-built, standalone trade, other building-code categories, and master-plan approvals.

The [City of Los Angeles LADBS issued-permit dataset](https://data.lacity.org/d/pi9x-tg5x) is the second source. Its 30-day collection covers explicit new or replacement single-family dwellings, duplexes, apartments, offices and central catering kitchens. Accessory-only and phase-only work are excluded. The official issue timestamp is a local civil date. The export preserves the source's separate current status and links directly to its permit row.

- [Dashboard](https://destrynielsen-maker.github.io/California_Construction_Intelligence/)
- [Permit JSON](https://destrynielsen-maker.github.io/California_Construction_Intelligence/data/permits.json)
- [Permit CSV](https://destrynielsen-maker.github.io/California_Construction_Intelligence/data/permits.csv)
- [Source health](https://destrynielsen-maker.github.io/California_Construction_Intelligence/data/sources.json)
- [Source health CSV](https://destrynielsen-maker.github.io/California_Construction_Intelligence/data/source-health.csv)
- [New construction RSS](https://destrynielsen-maker.github.io/California_Construction_Intelligence/feeds/new-construction.xml)

Read source health for the latest official issue date, last collection attempt, and last successful refresh. The dashboard shows issuer-level coverage. Stable identities use state, issuing jurisdiction, and the official permit number.

Pull requests run read-only source checks. Production runs persist retained data and report collection failures without clearing history.

## Garden Grove

Garden Grove's [annual Building and Safety reports](https://ggcity.org/buildingpermit/start/browse) supply official dates for new detached homes, duplex permits and individually permitted townhomes. The collector uses the explicit issue date and documented jobsite and work scope. Case links open the city's public permit lookup. Multiple permits may belong to the same development.

## Sacramento

Sacramento's [City-issued permit report](https://data.cityofsacramento.org/datasets/issued-building-permits-current-year/explore) covers verified new single-family production permits in a rolling 45-day query. The City publishes its Applied and Issued events separately. The collector uses the Issued row's event date and preserves the separately reported current status. The report updates monthly. Sacramento County has separate permitting authority.

## Corona

The [CorStat building-permit source](https://corstat.coronaca.gov/dataset/CorStat-Building-Permits/2agx-camz) covers verified City-issued new primary detached single-family homes in a 90-day issue-date window. The collector reconciles the official issued timestamp, new-home classifications and narrative. Zero new qualifying issues can be a successful refresh. Source health marks qualifying coverage stale after 30 days and reports the last issue date separately from refresh time.

## San Francisco

The [Department of Building Inspection source](https://data.sf.gov/Housing-and-Buildings/Building-Permits/i98e-djp9) covers verified new apartment and office buildings in its legacy permit system. The collector uses the explicit issue date, permit types 1 and 2, and the official primary address flag. The current scope covers a rolling 30-day window. Accessory and partial-stage construction and applications from the separate PermitSF dataset fall outside this coverage.

## Irvine

The [City of Irvine permit search](https://permits.cityofirvine.org/irvinepermits/Default.asp?Build=PM.pmPermit.SearchForm&utask=normalview) covers currently issued New Residential Construction Permit records with an explicit production detached condo or 2- to 9-plex description. The collector reads the permit detail's Issued field, separate from its application and approval dates. To open a record, search its official permit number in the city portal.

## San Diego County

The [County Planning & Development Services building permits dataset](https://data.sandiegocounty.gov/Housing-and-Infrastructure/Building-Permits/red2-qccu) covers a rolling 30-day window of verified new primary single-family dwellings permitted by the County in unincorporated areas. The collector uses the County permit ID, explicit issued date, and official work scope. Jobsite locality comes from the source, including when a County record uses a city mailing name. [County public records jurisdiction](https://www.sandiegocounty.gov/content/sdc/pds/PRA/)

### San José

The city’s daily [Last 30 Days Building Permits](https://data.sanjoseca.gov/dataset/last-30-days-building-permits) export covers official issue dates. The collector reconciles the CSV against the city’s published row count and uses the official work, use and unit fields to identify new detached single-family homes. The commercial feed also includes selected new institutional buildings identified by the City as Church. These require a complete building, electrical, plumbing and mechanical approval set, positive floor space, zero dwelling units and an explicit building description. The [meditation center](https://permits.sanjoseca.gov/public-portal/permit?folderRSN=2216797) and [Master Zen House](https://permits.sanjoseca.gov/public-portal/permit?folderRSN=2216800) share project CP20-027 and retain distinct permits. Each result links to individual SJPermits evidence for the official date, work description and current status.


### Newport Beach

The [City of Newport Beach Active Building Permits map](https://nbgis.newportbeachca.gov/gispub/Dashboards/BuildingPermitsDash.htm) provides official active building permit numbers, dates and descriptions. The collector uses the map’s exact residential new-work records and links to each City permit detail. Coverage includes new detached homes and duplexes. Previously verified records remain in history after they leave the active map.

Automated collection is on access hold after three consecutive scheduled HTTP 403 responses. The dashboard and exports retain the previously verified records and the original collection timestamps. Resuming collection requires a City-approved access path.
