# Business impact simulation

## MAQ118 production shift

The starting schedule comes from the published five-minute textile dataset by Mota, Gomes, Faria, Ramos and Vale. The replay blocks the 17:45–18:45 window with a simulated outage. Both workflows have the same initial plan, information, staffed capacity, incident and permitted windows. Both select 18:45, finish the displaced one-hour operation at 19:45 and meet the modeled 23:00 shift boundary. Independent verification finds the other 12 operations unchanged and zero overlaps. The modeled machine outage lasts one hour in both paths. The difference in planned lateness and machine downtime is zero. The data contain no crew idle-time measurement. [Published production schedule](https://zenodo.org/records/4106746)

### One incident, central assumptions

| Active work | Assisted ordinary procedure | Relay |
| --- | ---: | ---: |
| Planner reads evidence and checks constraints | 5 min | Automated |
| Planner prepares the permitted change | 3 min | Automated |
| Planner enters the change once | 2 min | Local board commit |
| Planner checks the saved result or receipt | 2 min | 4 min |
| Planner handoff and receiving lead acknowledgement | 2 min | 2 min |
| **Total active work** | **14 min (0.23 person-h)** | **6 min (0.10 person-h)** |

The modeled difference is **8 person-minutes (0.13 person-h)**. It ranges from **3 minutes added to 8 minutes saved** across the three declared profiles. In the central profile the paths tie at 12 minutes of total Relay receipt review, with other activities fixed. With the central four-minute receipt review, a separate manual entry taking eight minutes also removes the advantage. The editable external-entry line starts at zero for the local-board comparison.

The **two-minute entry** is a proxy for one Excel-like schedule entry. Jacob Arthur de Beurs, University of Twente (2022), Table 5, black rows, estimates two minutes per step for transferring weekly plans into daily Excel production orders at TenCate Geosynthetics. Chapter 5 describes discussion with the planner, spreadsheet evaluation and work observation. We apply the proxy once to the ordinary path’s one entry. An external ERP still needs a tested authorized connector or manual transfer. [de Beurs, Table 5](https://essay.utwente.nl/fileshare/file/92546/deBeurs_BA_BMS.pdf#page=30)

The other durations are scenario assumptions. The study gives separate three-minute estimates for entering specifications and roughly 6.5 hours per week for its own proposed process improvement. Those figures concern TenCate's process. Published field work also identifies coordination and selecting responses under time constraints as work performed by planners. [de Beurs, Chapter 5](https://essay.utwente.nl/fileshare/file/92546/deBeurs_BA_BMS.pdf#page=47) · [de Snoo et al., rescheduling case study](https://research.rug.nl/en/publications/coordination-activities-of-human-planners-during-rescheduling-cas/)

## How the comparison works

The assisted planner checks the current plan first. If it fits, the planner records the update in one pass. If repair is needed, the planner considers the smallest permitted batch size first and takes the first valid batch. The search visits tasks in stable name order and each task's destinations in order of earliest slot, then team. The baseline can apply a valid batch as soon as it finds one, under the same permissions and deadline protections. A spreadsheet or planning tool can validate the constraints. A change touching ten tasks counts as one preparation batch and one save. If the case requires a review, both paths include modeled planner and owner work. An authorization supplied as an event is charged to the owner in both paths. Pending exceptions remain pending after triage.

The baseline has a declared decision policy and uses the same transactional validation. Its Python replay implements the policy so the result is reproducible. The human workload comes from counted activities and editable rates. Relay uses the normal worker on a second fresh board. Both workflows write, reopen a reader, check the persisted plan and produce a receipt. [Paired workflow traces with audit proofs](business-impact.json)

All 15 default console scenarios are represented. A settled schedule can report zero **planned** lateness against its promises. An unresolved constraint without a verified finish reports insufficient data. The existing commitment in the scope-request case is still on plan and the extra work has no approved due date. Machine downtime and crew idle time are reported where the inputs supply a time window. Person-hours, machine-hours and delay hours are separate indicators. Labor estimates cover the response through handoff and triage. An actual downstream response or final exception resolution would add work. Installation, connector development and adoption costs are outside the incident estimate.

The default monthly example is a synthetic small delivery team mix of two shared migrations, one ten-task deferral, two QA coverage changes, four routine updates, one scope request and one approval withdrawal. The central estimate is **145 vs 86 person-minutes (2.42 vs 1.43 person-h)**, a difference of **59 minutes (0.98 person-h)**. Across the same mix and fixed profiles, the difference ranges from **33 minutes added to 59 minutes saved**. The mix is adjustable. Incident frequencies are scenario assumptions. The console's 19,704 alternative settings are a separate engineering test.

## Software delivery

Both workflows protect the two promises in the synthetic ten-move example and shift the same ten hours of assigned work. Under central work assumptions, both report zero planned lateness and the labor estimates are 14 vs 6 active minutes. The routine update is **2 vs 2 minutes** in the same profile. In the unfavorable profile Relay takes longer on routine work.

An additional sample uses the native Jira Original Estimate and Time Spent fields. The published JOSSE archive contains raw Jira exports and a curated database. The replay matches issue key and time spent to the curated file and uses the exported Jira estimate as the opening value. The retrospective expert annotations remain separate. Jira exports the time fields in seconds. We preserve both raw fields and convert exactly to integer hours. The initial board receives the estimate, then a completed-effort event supplies the logged time at the modeled close checkpoint while the synthetic planning window is still open. Capacity, other tasks, due dates and replay timing are simulated. The CSV does not give the timestamp when the original estimate was entered. [Alhamed and Storer, JOSSE](https://zenodo.org/records/7022735) · [Alhamed, methodology §4.3](https://theses.gla.ac.uk/83231/1/2022AlhamedPhD.pdf#page=69) · [Atlassian, CSV time fields](https://support.atlassian.com/jira-cloud-administration/docs/import-data-from-a-csv-file/)

Four of the six imported tickets fit the simulated capacity and both procedures leave the assignments in place. At central rates those cases take two modeled active minutes each in both paths. The other two exceed the usable capacity and both paths open a review. Their actual follow-up schedule and lateness are unknown.

The sample takes the first two eligible keys in ASCII order per Apache, JBoss and Spring across the supplied exports. For repeated keys it uses the first eligible row in filename order and then source row order. It requires a resolution timestamp, native positive estimates and logged effort of 1–40 whole hours, and one matching curated row. It keeps the ticket key, source CSV and row ordinal, source seconds, reference and SHA-256 of the source files. The effort variance reflects logged development work. The separate activity model supplies the coordination estimate. [Selected source rows](josse-sample.json) · [Imported plan replays and paired receipts](josse-replay.json)

## Reproduce offline

Run these commands from the repository root. **Reports → Planning work per incident** displays the same calculator. Open **Monthly incident mix** in Reports to edit incident frequencies. The detail panel lets you select an incident, choose a profile, edit minutes or monthly counts, and download both receipts or your exact calculator inputs.

```sh
python3 -m examples.business_impact
python3 -m examples.business_impact --settings impact-settings.json
python3 -m examples.business_impact --replay /tmp/relay-impact-replay.json
python3 -m examples.josse_replay
```

The replay rebuilds the paired traces and checks the final SQLite plans. New receipts have new timestamps and audit heads. To repeat the source selection, pass the local [JOSSE ZIP](https://zenodo.org/records/7022735) to the same command.

```sh
python3 -m examples.josse_replay --source-zip /path/to/JOSSE_Dataset.zip
python3 -m relay verify-proof /path/to/receipt.json --head SAVED_SHA256
```

For an individual receipt, read its saved head from the matched workflow in the trace bundle. The bundles identify the initial fixture, ordered events, verified moves or reviews, activity counts and audit heads.
