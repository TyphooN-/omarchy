import QtQuick
import qs.Commons

// The native Local surface. Unknown telemetry is never converted to zero.
// The clock invalidates live claims even when a collector dies without writing.
Text {
  id: root
  property var provider: null
  property double nowMs: Date.now()
  readonly property string statusText: formatStatus()
  text: statusText
  textFormat: Text.PlainText
  wrapMode: Text.WrapAnywhere
  color: Color.foreground
  font.family: Style.font.family
  font.pixelSize: Style.font.caption

  Timer {
    interval: 1000
    running: root.visible
    repeat: true
    onTriggered: root.nowMs = Date.now()
  }

  function numeric(value) {
    return typeof value === "number" && isFinite(value) && value >= 0 && value <= 9007199254740991
  }

  function valueText(value) {
    return numeric(value) ? String(value) : "unavailable"
  }

  function ageText(value) {
    if (!numeric(value)) return "unavailable"
    var age = nowMs / 1000 - value
    return age < 0 ? "clock correction" : Math.floor(age) + "s ago"
  }

  function mondayDate() {
    var date = new Date(nowMs)
    date.setDate(date.getDate() - (date.getDay() + 6) % 7)
    return date.getFullYear() + "-" + String(date.getMonth() + 1).padStart(2, "0") + "-" + String(date.getDate()).padStart(2, "0")
  }

  function formatStatus() {
    if (!provider) return "Local observations unavailable (not zero usage)"
    var live = provider.localLive
    var week = provider.calendarWeek
    if (!live && !week)
      return "Legacy observation · live freshness unavailable\n" + String(provider.usageStatusText || "History unavailable (not zero usage)")
    var lines = ["Local · llama.cpp router"]
    var age = live && numeric(live.observedAt) ? nowMs / 1000 - live.observedAt : -1
    var fresh = age >= 0 && live && numeric(live.staleAfterSec) && age <= Math.min(live.staleAfterSec, 30)
    if (!fresh) {
      lines.push("Live telemetry stale or unavailable · activity/rates/context unknown")
    } else {
      lines.push(String(live.status || "Activity unknown"))
      var models = Array.isArray(live.models) ? live.models.slice(0, 16) : []
      for (var i = 0; i < models.length; i++) {
        var model = models[i] || {}
        lines.push(String(model.model || "Unknown model").slice(0, 256) + " · " + String(model.state || "activity unknown"))
        lines.push("Active " + valueText(model.activeRequests) + " · queued " + valueText(model.queuedRequests) + " · slots " + valueText(model.slotCount))
        if (model.state === "processing") {
          var task = []
          var averages = []
          var rates = model.engineRates || {}
          for (var phase of ["generation", "prompt"]) {
            var label = phase === "generation" ? "Generation " : "prompt "
            var rate = model[phase + "TokPerSec"]
            if (numeric(rate) && rate > 0 && numeric(model.rateWindowSec) && model.rateWindowSec > 0)
              task.push(label + rate + " tok/s")
            else if (numeric(rates[phase]) && rates[phase] > 0)
              averages.push(label + rates[phase] + " tok/s")
          }
          if (task.length) {
            lines.push(task.join(" · "))
            lines.push("Sampled " + model.rateWindowSec + "s · current slot/tasks (wall-clock)")
          }
          if (averages.length) lines.push("Engine averages (not current-task) · " + averages.join(" · "))
          else if (!task.length) lines.push("Waiting for stable current-task samples")
        }
        lines.push("Context/cache sequence " + valueText(model.contextUsed) + "/" + valueText(model.contextCapacity)
          + " · reused prompt cache " + valueText(model.promptCacheTokens))
        lines.push("KV occupancy " + valueText(model.kvCacheTokens)
          + (numeric(model.kvCacheUsageRatio) && model.kvCacheUsageRatio <= 1 ? " · " + (model.kvCacheUsageRatio * 100).toFixed(1) + "%" : ""))
        if (model.metricsState !== "available") lines.push("Metrics " + String(model.metricsState || "unavailable") + " · history retained")
        if (model.slotsState !== "available") lines.push("Slots " + String(model.slotsState || "unavailable") + " · task rates/context unavailable")
      }
    }
    lines.push("Live sample " + ageText(live ? live.observedAt : null))
    if (week) {
      var currentWeek = String(week.startDate) === mondayDate()
      lines.push((currentWeek ? "This week" : "Recorded week (not current)") + " · Monday " + String(week.startDate || "unknown") + " · " + String(week.timezone || "local timezone"))
      lines.push(numeric(week.totalTokens)
        ? valueText(week.totalTokens) + " observed tokens · evaluated input " + valueText(week.inputTokens) + " + generated output " + valueText(week.outputTokens)
        : "History unavailable (not zero usage)")
      lines.push("Partial coverage · " + valueText(week.recordedDays) + "/" + valueText(week.elapsedDays) + " days recorded · " + valueText(week.samples) + " new samples")
      if (week.legacySamplesUnknown) lines.push("Legacy sample counts unknown")
      lines.push("Last token sample " + ageText(week.lastSampleAt))
    } else {
      lines.push("Calendar-week history unavailable (not zero usage)")
    }
    lines.push("Sampled engine counts · cached input excluded · not full usage accounting")
    return lines.join("\n")
  }
}
