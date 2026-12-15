import QtQuick
import QtQuick.Controls
import qs.Commons
import qs.Commons as Commons

// Keep the three windows visible together, independently of the rotating hero.
Row {
  id: root
  required property var source
  required property color foreground
  required property string fontFamily
  readonly property var totals: source.tokenTotals
  spacing: Style.space(8)

  Repeater {
    model: [Commons.I18n.t("agents.tokenDay"), Commons.I18n.t("agents.tokenWeek"), Commons.I18n.t("agents.tokenHistory")]

    Column {
      required property int index
      required property string modelData
      readonly property var count: [root.totals.today, root.totals.week, root.totals.recorded][index]
      width: (root.width - 2 * root.spacing) / 3
      spacing: Style.space(2)

      Text {
        width: parent.width
        text: parent.count === null ? "—" : root.source.formatTokenCount(parent.count)
        textFormat: Text.PlainText
        color: root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.body
        font.bold: true
        wrapMode: Text.Wrap
      }
      Text {
        width: parent.width
        text: parent.modelData
        textFormat: Text.PlainText
        color: root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        wrapMode: Text.Wrap
      }
    }
  }

  HoverHandler { id: hover }
  ToolTip.visible: hover.hovered
  ToolTip.delay: 300
  ToolTip.text: {
    var lines = []
    if (totals.today !== null) lines.push(Commons.I18n.tn("agents.tokensToday", totals.today).arg(Commons.I18n.formatNumber(totals.today)))
    if (totals.week !== null) lines.push(Commons.I18n.tn("agents.tokensThisWeek", totals.week).arg(Commons.I18n.formatNumber(totals.week)))
    if (totals.recorded !== null) lines.push(Commons.I18n.tn("agents.tokensRecorded", totals.recorded).arg(Commons.I18n.formatNumber(totals.recorded)))
    lines.push(Commons.I18n.t("agents.tokenCoverage"))
    return lines.join("\n")
  }
}
