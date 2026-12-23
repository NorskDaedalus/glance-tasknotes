# Checking the recurring-task port against TaskNotes itself

`glance_tasknotes/recurrence.py` re-implements how TaskNotes completes one occurrence of a repeating task.
To make sure it behaves identically, `make_golden.py` feeds scenarios to TaskNotes' **real**
`buildRecurringTaskCompletePlan` (bundled with esbuild and run in Node) and records the answers in
`tests/fixtures/tasknotes_plan_golden.json`. The normal test-suite replays that file, so you don't need Node.

Regenerate it after a TaskNotes update:

```bash
git clone --depth 1 https://github.com/callumalpass/tasknotes
mkdir oracle && cd oracle && npm init -y
npm i esbuild @tasknotes/model rrule date-fns date-fns-tz @date-fns/tz yaml
cp ../glance-tasknotes/tests/tools/oracle/* .
# edit entry.ts so it points at ../tasknotes/src/services/task-service/taskRecurringPlanning.ts
node build.mjs            # bundles the planner (stubbing Obsidian, i18n and the logger) into plan.cjs
cd ../glance-tasknotes && python tests/tools/make_golden.py --oracle ../oracle --sample 600
```

The last full run compared 336,384 scenarios (daily/weekly/monthly/yearly rules, COUNT/UNTIL, both anchors,
moved occurrences, due-date offsets, status resets, un-completing) against TaskNotes 5.2.0 with no differences.
