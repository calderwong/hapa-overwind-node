#!/usr/bin/env node

import fs from 'node:fs/promises';
import { appendEvent } from '/Users/calderwong/Documents/Codex/2026-05-27/can-you-generate-me-some-concept/hapa-overwatch-kanban/src/overwatch-core.mjs';

const [reportPath, statusText = '1'] = process.argv.slice(2);
let report = {};
try {
  report = JSON.parse(await fs.readFile(reportPath, 'utf8'));
} catch {
  report = { ok: false, error: 'refresh_report_unavailable' };
}

const health = report.health || {};
const counts = health.counts || {};
const processStatus = Number(statusText);
const ok = processStatus === 0 && report.ok === true && health.status !== 'degraded';
const body = ok
  ? `Metrics refresh ${report.run_id || 'unknown'} current: ${counts.sources || 0} sources and ${counts.metrics || 0} metrics passed freshness gates.`
  : `Metrics refresh ${report.run_id || 'unknown'} degraded/failed: process=${processStatus}, source_issues=${counts.source_issues || 0}, metric_issues=${counts.metric_issues || 0}, error=${report.error || 'see refresh report'}.`;

const links = [];
if (report.report_path) links.push({ label: 'Metrics refresh report', href: report.report_path });
await appendEvent('hapa-app-hapa-overwind-node', {
  type: 'telemetry',
  actor: 'hapa-overwind-node',
  task_id: 'ow-metrics-012-freshness-observability-and-gates',
  protocol: { truthStatus: ok ? 'verified_telemetry' : 'degraded_telemetry', source: 'metrics-refresh-scheduler' },
  links,
  payload: {
    body,
    run_id: report.run_id || null,
    refresh_ok: report.ok === true,
    process_status: processStatus,
    health_status: health.status || 'unknown',
    source_issues: counts.source_issues || 0,
    metric_issues: counts.metric_issues || 0,
    reconciliation: report.direct_sources?.sources?.turns?.reconciliation || null,
  },
});
