import type { Action, Finding } from './api';

export const formatDate = (iso: string | null) =>
  iso
    ? new Date(iso).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' })
    : 'Unknown';

const relative = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' });

export function formatRelative(iso: string | null, empty = 'Never') {
  if (!iso) {
    return empty;
  }
  const seconds = (new Date(iso).getTime() - Date.now()) / 1000;
  const size = Math.abs(seconds);
  if (size < 60) {
    return seconds < 0 ? 'just now' : 'in under a minute';
  }
  if (size < 3600) {
    return relative.format(Math.round(seconds / 60), 'minute');
  }
  if (size < 86400) {
    return relative.format(Math.round(seconds / 3600), 'hour');
  }
  return relative.format(Math.round(seconds / 86400), 'day');
}

export const episodeNumber = (finding: Finding) =>
  `${finding.season}x${String(finding.episode).padStart(2, '0')}`;

export type Tone = 'default' | 'info' | 'success' | 'warning' | 'danger' | 'queue';

export function actionStatus({ kind, status }: Action): { text: string; tone: Tone } {
  switch (status) {
    case 'sending':
      return { text: 'Sending', tone: 'info' };
    case 'sent':
      return { text: kind === 'grab' ? 'Accepted' : 'Search Started', tone: 'success' };
    case 'refused':
      return { text: kind === 'grab' ? 'Not Grabbed' : 'Not Searched', tone: 'warning' };
    case 'failed':
      return { text: 'Failed', tone: 'danger' };
    case 'unknown':
      return { text: 'Unknown', tone: 'warning' };
  }
}

export function formatSize(bytes: number) {
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  const power = bytes > 0 ? Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), 4) : 0;
  return `${(bytes / 1024 ** power).toFixed(power > 2 ? 1 : 0)} ${units[power]}`;
}

/** The one thing most worth knowing about an item right now. */
export function statusOf(finding: Finding): { text: string; tone: Tone } {
  switch (finding.acquisition) {
    case 'queued':
      return { text: 'Queued', tone: 'queue' };
    case 'importPending':
      return { text: 'Importing', tone: 'queue' };
    case 'importFailed':
      return { text: 'Import Failed', tone: 'danger' };
    case 'downloadFailed':
      return { text: 'Download Failed', tone: 'danger' };
  }
  switch (finding.availability) {
    case 'unreleased':
      return { text: finding.kind === 'episode' ? 'Not Aired' : 'Not Released', tone: 'info' };
    case 'inCinemas':
      return { text: 'In Cinemas', tone: 'info' };
    case 'unknown':
      return { text: 'Date Unknown', tone: 'default' };
  }
  return finding.acquisition === 'unknown'
    ? { text: 'Queue Unknown', tone: 'warning' }
    : { text: 'Missing', tone: 'warning' };
}

/** What the user could do next. */
export function nextStep(finding: Finding): string {
  const app = finding.applicationName;
  if (finding.excluded) {
    return 'You excluded this. Restore it to see it with the other missing items.';
  }
  switch (finding.acquisition) {
    case 'queued':
    case 'importPending':
      return `Nothing to do. ${app} already has this on the way.`;
    case 'importFailed':
      return `Resolve the import in ${app}'s queue. Don't search again until then, or you may download it twice.`;
    case 'downloadFailed':
      return `Check the failed download in ${app}'s queue before searching again.`;
    case 'unknown':
      return `Reconnect the download client in ${app}. Until then, this may already be downloading.`;
  }
  if (finding.evidence.some((item) => item.label === 'Exclusions')) {
    return `If you want it after all, take it off ${app}'s exclusion list, then add it there.`;
  }
  if (finding.reason === 'notInLibrary') {
    return `If you want it, add it in ${app}.`;
  }
  if (!finding.monitored) {
    return `If you want it, turn on monitoring in ${app}.`;
  }
  if (finding.availability !== 'available') {
    return `Wait. ${app} is monitoring it and can pick it up after release.`;
  }
  return finding.canSearch
    ? `Choose Search to have ${app} look for it now.`
    : `Search for it in ${app}, or allow searches for ${app} under Settings > Applications.`;
}
