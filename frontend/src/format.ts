import type { Action, Download, Finding, LibraryItem, MediaRequest } from './api';

export const formatDate = (iso: string | Date | null) =>
  iso
    ? new Date(iso).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' })
    : 'Unknown';

/** The local day something comes out. Movies have a date and no time, sent as midnight UTC. */
export function releaseDay({ kind, releaseDate }: Finding): Date | null {
  if (!releaseDate) {
    return null;
  }
  const date = new Date(releaseDate);
  return kind === 'movie'
    ? new Date(date.getUTCFullYear(), date.getUTCMonth(), date.getUTCDate())
    : new Date(date.getFullYear(), date.getMonth(), date.getDate());
}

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

export function actionStatus({ kind, status, grabbed }: Action): { text: string; tone: Tone } {
  switch (status) {
    case 'sending':
      return { text: 'Sending', tone: 'info' };
    case 'sent':
      if (kind === 'search' && grabbed !== null) {
        return grabbed
          ? { text: 'Release Grabbed', tone: 'success' }
          : { text: 'Nothing Downloaded', tone: 'warning' };
      }
      return {
        text: {
          search: 'Search Started',
          grab: 'Accepted',
          import: 'Imported',
          add: 'Added',
          remove: 'Removed',
          list: 'Changed',
          unblock: 'Unblocked',
        }[kind],
        tone: 'success',
      };
    case 'refused':
      return {
        text: {
          search: 'Not Searched',
          grab: 'Not Grabbed',
          import: 'Not Imported',
          add: 'Not Added',
          remove: 'Not Removed',
          list: 'Not Changed',
          unblock: 'Not Unblocked',
        }[kind],
        tone: 'warning',
      };
    case 'failed':
      return { text: 'Failed', tone: 'danger' };
    case 'unknown':
      return { text: 'Unknown', tone: 'warning' };
  }
}

export function downloadStatus({ status }: Download): { text: string; tone: Tone } {
  switch (status) {
    case 'queued':
      return { text: 'Queued', tone: 'default' };
    case 'downloading':
      return { text: 'Downloading', tone: 'queue' };
    case 'importing':
      return { text: 'Importing', tone: 'queue' };
    case 'ready':
      return { text: 'Waiting for Sonarr', tone: 'queue' };
    case 'imported':
      return { text: 'Imported', tone: 'success' };
    case 'failed':
      return { text: 'Failed', tone: 'danger' };
    case 'cancelled':
      return { text: 'Cancelled', tone: 'default' };
    case 'interrupted':
      return { text: 'Interrupted', tone: 'warning' };
    case 'unknown':
      return { text: 'Unknown', tone: 'warning' };
  }
}

export function formatDuration(seconds: number | null) {
  if (seconds === null) {
    return '';
  }
  const total = Math.round(seconds);
  const parts = [Math.floor(total / 3600), Math.floor(total / 60) % 60, total % 60];
  return (parts[0] ? parts : parts.slice(1))
    .map((part, index) => (index ? String(part).padStart(2, '0') : part))
    .join(':');
}

export function formatSize(bytes: number) {
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  const power = bytes > 0 ? Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), 4) : 0;
  return `${(bytes / 1024 ** power).toFixed(power > 2 ? 1 : 0)} ${units[power]}`;
}

/** The one thing most worth knowing about an item right now. */
export function statusOf(finding: Finding): { text: string; tone: Tone } {
  if (finding.downloading) {
    return { text: 'Downloading', tone: 'queue' };
  }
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

export function libraryStatus(item: LibraryItem): { text: string; tone: Tone } {
  if (item.missing) {
    return {
      text: item.kind === 'movie' ? 'Missing' : `${item.missing} Missing`,
      tone: item.monitored ? 'warning' : 'default',
    };
  }
  if (item.kind === 'movie') {
    return item.owned
      ? { text: 'Downloaded', tone: 'success' }
      : { text: 'Not Available Yet', tone: 'info' };
  }
  if (!item.owned) {
    return { text: 'Not Aired Yet', tone: 'info' };
  }
  return { text: item.owned < item.total ? 'Up to Date' : 'Complete', tone: 'success' };
}

export function requestStatus(request: MediaRequest): { text: string; tone: Tone } {
  if (request.finding) {
    return statusOf(request.finding);
  }
  switch (request.state) {
    case 'pending':
      return { text: 'Awaiting Approval', tone: 'info' };
    case 'failed':
      return { text: 'Failed in Seerr', tone: 'danger' };
    case 'missing':
      return {
        text: request.missing ? `${request.missing} Missing` : 'Missing',
        tone: 'warning',
      };
    case 'upcoming':
      return { text: 'Not Out Yet', tone: 'info' };
    case 'untracked':
      return { text: request.kind === 'movie' ? 'Not in Radarr' : 'Not in Sonarr', tone: 'danger' };
    case 'unclear':
      return { text: 'Unclear', tone: 'warning' };
    case 'unknown':
      return { text: 'Not Checked', tone: 'default' };
    case 'arrived':
      return { text: 'Arrived', tone: 'success' };
  }
}

/** What the user could do next. */
export function nextStep(finding: Finding): string {
  const app = finding.applicationName;
  if (finding.snoozedUntil) {
    return `You snoozed this until ${formatDate(finding.snoozedUntil)}. It comes back by itself, or restore it now.`;
  }
  if (finding.excluded) {
    return 'You excluded this. Restore it to see it with the other missing items.';
  }
  if (finding.downloading) {
    return 'Nothing to do. Harvestarr is downloading a video of it. See Activity > Queue.';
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
    return `If you want it after all, add it. ${app}'s exclusion list only stops lists from adding it.`;
  }
  if (finding.reason === 'notInLibrary') {
    return `If you want it, add it to ${app}.`;
  }
  if (!finding.monitored) {
    return `If you want it, turn on monitoring in ${app}.`;
  }
  if (finding.availability !== 'available') {
    return `Wait. ${app} is monitoring it and can pick it up after release.`;
  }
  if (finding.canStream) {
    return 'Choose Interactive Search to see whether its stream has it.';
  }
  return finding.canSearch
    ? `Choose Search to have ${app} look for it now.`
    : `Search for it in ${app}, or allow searches for ${app} under Settings > Applications.`;
}
