// Runs TaskNotes' real buildRecurringTaskCompletePlan for scenarios read from stdin (JSON array).
process.env.TZ = "UTC";
const RealDate = Date;
function setNow(iso) {
  const fixed = new RealDate(iso).getTime();
  global.Date = class extends RealDate {
    constructor(...a) { if (a.length === 0) super(fixed); else super(...a); }
    static now() { return fixed; }
  };
}
const plan = require("./plan.cjs");
const input = JSON.parse(require("fs").readFileSync(0, "utf8"));
const out = input.map((sc) => {
  setNow(sc.now + "T12:00:00Z");
  try {
    const p = plan.buildRecurringTaskCompletePlan({
      freshTask: sc.task,
      targetDate: new Date(sc.target + "T00:00:00Z"),
      currentTimestamp: "TS",
      maintainDueDateOffsetInRecurring: !!sc.maintain,
      statusAfterOccurrence: sc.statusAfter,
      seriesEndStatuses: sc.seriesEnd ? {
        completedStatus: "done", reopenedStatus: "open",
        isCompletedStatus: (s) => s === "done",
      } : undefined,
    });
    const u = p.updatedTask;
    return { ok: true, newComplete: p.newComplete, dateStr: p.dateStr, complete_instances: u.complete_instances ?? null,
      skipped_instances: u.skipped_instances ?? null, recurrence: u.recurrence, scheduled: u.scheduled ?? null, due: u.due ?? null,
      status: u.status ?? null, recurrence_original_date: u.recurrence_original_date ?? null };
  } catch (e) { return { ok: false, error: String(e.message || e) }; }
});
global.Date = RealDate;
console.log(JSON.stringify(out));
