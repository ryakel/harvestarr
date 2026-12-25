import { type Query, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef } from 'react';

/** The URL base, from the <base> tag the server adds. Empty in development. */
export const urlBase = document.querySelector('base')
  ? new URL(document.baseURI).pathname.replace(/\/$/, '')
  : '';

export interface Evidence {
  label: string;
  value: string;
  verdict: 'info' | 'ok' | 'warning';
}

export interface Finding {
  id: number;
  applicationId: number;
  applicationName: string;
  applicationKind: 'sonarr' | 'radarr';
  kind: 'movie' | 'episode';
  groupKey: string | null;
  groupTitle: string | null;
  externalIds: Record<string, string | number>;
  title: string;
  year: number | null;
  season: number | null;
  episode: number | null;
  releaseDate: string | null;
  reason: 'notInLibrary' | 'missingFile';
  explanation: string;
  monitored: boolean;
  availability: 'available' | 'inCinemas' | 'unreleased' | 'unknown';
  acquisition: 'none' | 'queued' | 'importPending' | 'importFailed' | 'downloadFailed' | 'unknown';
  identityConfirmed: boolean;
  evidence: Evidence[];
  firstSeenAt: string;
  lastSeenAt: string;
  excluded: boolean;
  snoozedUntil: string | null;
  canSearch: boolean;
  canStream: boolean;
  downloading: boolean;
  link: string | null;
  requestedBy: string[];
}

export interface Page<T> {
  page: number;
  pageSize: number;
  totalRecords: number;
  records: T[];
}

export interface Collection {
  key: string;
  applicationId: number;
  applicationName: string;
  title: string;
  monitored: boolean;
  total: number;
  owned: number;
  excluded: boolean;
  snoozedUntil: string | null;
  missing: Finding[];
}

export interface Application {
  id: number;
  kind: 'sonarr' | 'radarr';
  name: string;
  baseUrl: string;
  externalUrl: string | null;
  enabled: boolean;
  version: string | null;
  allowSearch: boolean;
  allowImport: boolean;
  allowManage: boolean;
  importPath: string | null;
  decides: boolean; // whether it chooses videos itself
  lastSuccessAt: string | null;
  lastError: string | null;
}

export interface ApplicationInput {
  id?: number;
  kind: 'sonarr' | 'radarr';
  name: string;
  baseUrl: string;
  externalUrl: string | null;
  apiKey?: string;
  enabled: boolean;
  allowSearch: boolean;
  allowImport: boolean;
  allowManage: boolean;
  importPath: string | null;
  decides: boolean;
}

export interface Health {
  source: string;
  type: 'notice' | 'warning' | 'error';
  message: string;
  applicationId: number | null;
  emptyLibraryHeld: boolean;
}

export interface Task {
  applicationId: number;
  name: string;
  intervalMinutes: number;
  running: boolean;
  lastExecution: string | null;
  lastDurationSeconds: number | null;
  lastStatus: string | null;
  nextExecution: string | null;
}

export interface ScanEvent {
  id: number;
  applicationName: string;
  trigger: string;
  status: 'running' | 'success' | 'failed' | 'interrupted';
  startedAt: string;
  finishedAt: string | null;
  added: number;
  resolved: number;
  openFindings: number;
  message: string | null;
}

export interface Action {
  id: number;
  applicationName: string;
  title: string;
  kind: 'search' | 'grab' | 'import' | 'add' | 'remove' | 'list' | 'unblock';
  automatic: boolean;
  releaseTitle: string | null;
  status: 'sending' | 'sent' | 'refused' | 'failed' | 'unknown';
  message: string | null;
  requestedAt: string;
  grabbed: number | null;
  pending: boolean;
}

export interface SystemStatus {
  version: string;
  demo: boolean;
  urlBase: string;
  configDirectory: string;
  stagingDirectory: string | null;
  importSeries: string[];
}

export interface Session {
  authenticated: boolean;
  setupRequired: boolean;
  demo: boolean;
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number
  ) {
    super(message);
  }
}

export async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${urlBase}/api/v1/${path}`, {
      method,
      headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError('Harvestarr is not responding', 0);
  }
  const text = await response.text();
  if (!response.ok) {
    let message = `Request failed (HTTP ${response.status})`;
    try {
      const { detail } = JSON.parse(text);
      message = Array.isArray(detail)
        ? detail.map((item) => String(item.msg).replace(/^Value error, /, '')).join('. ')
        : (detail ?? message);
    } catch {
      // Not JSON; keep the generic message.
    }
    throw new ApiError(message, response.status);
  }
  return (text ? JSON.parse(text) : null) as T;
}

const get = <T>(path: string) => request<T>('GET', path);

export const useSession = () =>
  useQuery({ queryKey: ['session'], queryFn: () => get<Session>('auth/session') });

export interface PageRequest {
  page: number;
  pageSize: number;
  sortKey: string;
  sortDirection: 'ascending' | 'descending';
  filter: string;
  query: string;
  specials?: boolean;
}

export const useWanted = (kind: 'movie' | 'episode', params: PageRequest) =>
  useQuery({
    queryKey: ['wanted', kind, params],
    queryFn: () =>
      get<Page<Finding>>(
        `wanted/${kind}?${new URLSearchParams(
          Object.entries(params)
            .filter(([, value]) => value !== undefined)
            .map(([key, value]) => [key, String(value)])
        )}`
      ),
    placeholderData: (previous) => previous,
  });

export const useCollections = (filter: string) =>
  useQuery({
    queryKey: ['wanted', 'collection', filter],
    queryFn: () => get<Collection[]>(`wanted/collection?filter=${filter}`),
    placeholderData: (previous) => previous,
  });

export const useCalendar = (start: Date, end: Date, filter: string) =>
  useQuery({
    queryKey: ['wanted', 'calendar', start.toISOString(), end.toISOString(), filter],
    queryFn: () =>
      get<Finding[]>(
        `calendar?${new URLSearchParams({
          start: start.toISOString(),
          end: end.toISOString(),
          filter,
        })}`
      ),
  });

export const useSummary = () =>
  useQuery({
    queryKey: ['wanted', 'summary'],
    queryFn: () =>
      get<{ movies: number; episodes: number; collections: number }>('wanted/summary'),
  });

export interface LibraryItem {
  id: number;
  applicationId: number;
  applicationName: string;
  kind: 'movie' | 'series';
  title: string;
  year: number | null;
  addedAt: string | null;
  monitored: boolean;
  total: number;
  owned: number;
  missing: number;
  poster: string | null;
  link: string | null;
}

export const useLibrary = (params: PageRequest & { kind: 'movie' | 'series' }) =>
  useQuery({
    queryKey: ['library', params],
    queryFn: () =>
      get<Page<LibraryItem>>(
        `library?${new URLSearchParams(
          Object.entries(params).map(([key, value]) => [key, String(value)])
        )}`
      ),
    placeholderData: (previous) => previous,
  });

export const useLibraryItem = (id: number) =>
  useQuery({
    queryKey: ['library', 'item', id],
    queryFn: () => get<{ item: LibraryItem; findings: Finding[] }>(`library/${id}`),
  });

/** Something that can be added to Radarr or Sonarr. */
export interface Found {
  externalId: number;
  title: string;
  year: number | null;
  overview: string | null;
  inLibrary: boolean;
}

export interface AddChoices {
  profiles: { id: number; name: string }[];
  folders: string[];
  profileId: number | null;
  folder: string | null;
  monitor: string;
}

export const useLookup = (applicationId: number, term: string) =>
  useQuery({
    queryKey: ['releases', 'lookup', applicationId, term],
    queryFn: () =>
      get<Found[]>(
        `library/lookup?${new URLSearchParams({ applicationId: String(applicationId), term })}`
      ),
    enabled: term !== '',
  });

export const useAddChoices = (applicationId: number) =>
  useQuery({
    queryKey: ['releases', 'choices', applicationId],
    queryFn: () => get<AddChoices>(`library/choices?applicationId=${applicationId}`),
  });

/** The applications of a kind that things can be added to and removed from. */
export const useManaged = (kind: 'sonarr' | 'radarr') =>
  useApplications().data?.filter(
    (app) => app.kind === kind && app.enabled && app.allowManage
  ) ?? [];

export interface ImportList {
  id: number;
  name: string;
  source: string;
  folder: string | null;
  on: boolean;
  onlySuggests: boolean;
}

/** Something that lists may not add. */
export interface Blocked {
  id: number;
  externalId: number;
  name: string;
}

export interface ApplicationLists {
  applicationId: number;
  applicationName: string;
  kind: 'sonarr' | 'radarr';
  canChange: boolean;
  link: string;
  error: string | null;
  syncLevel: string;
  lists: ImportList[];
  blocked: Blocked[];
}

export const useLists = () =>
  useQuery({ queryKey: ['lists'], queryFn: () => get<ApplicationLists[]>('list') });

export interface SeerrConnection {
  baseUrl: string;
  externalUrl: string | null;
  version: string | null;
  lastSuccessAt: string | null;
  lastError: string | null;
}

/** Null when it is not connected. */
export const useSeerr = () =>
  useQuery({
    queryKey: ['seerr'],
    queryFn: () => get<SeerrConnection | null>('seerr'),
    refetchInterval: ({ state: { data } }) =>
      data ? (data.lastSuccessAt || data.lastError ? 10_000 : 1000) : false,
  });

export interface MediaRequest {
  id: number;
  kind: 'movie' | 'tv';
  title: string | null;
  year: number | null;
  tmdbId: number;
  seasons: number[];
  is4K: boolean;
  requestedBy: string;
  requestedAt: string;
  state:
    | 'pending'
    | 'failed'
    | 'missing'
    | 'upcoming'
    | 'untracked'
    | 'unclear'
    | 'unknown'
    | 'arrived';
  explanation: string;
  missing: number;
  finding: Finding | null;
  link: string;
}

export const useRequests = (filter: string, page: number, pageSize: number) =>
  useQuery({
    queryKey: ['wanted', 'request', filter, page],
    queryFn: () =>
      get<Page<MediaRequest>>(`request?filter=${filter}&page=${page}&pageSize=${pageSize}`),
    placeholderData: (previous) => previous,
    // Titles come in after the requests themselves.
    refetchInterval: ({ state: { data } }) =>
      data?.records.some((row) => row.title === null) ? 10_000 : false,
  });

export const useWaitingRequests = () =>
  useQuery({
    queryKey: ['wanted', 'request', 'summary'],
    queryFn: () => get<{ waiting: number }>('request/summary'),
  });

export const useApplications = () =>
  useQuery({ queryKey: ['applications'], queryFn: () => get<Application[]>('application') });

export const useHealth = () =>
  useQuery({ queryKey: ['health'], queryFn: () => get<Health[]>('health'), refetchInterval: 30_000 });

export const useStatus = () =>
  useQuery({ queryKey: ['status'], queryFn: () => get<SystemStatus>('system/status') });

export const useEvents = () =>
  useQuery({ queryKey: ['events'], queryFn: () => get<ScanEvent[]>('system/event') });

export const useTasks = () =>
  useQuery({
    queryKey: ['tasks'],
    queryFn: () => get<Task[]>('system/task'),
    refetchInterval: (query) => (query.state.data?.some((task) => task.running) ? 1000 : 15_000),
  });

/** Refresh every page once a scan or download finishes, whoever started it. */
export function useRefreshAfterScans() {
  const client = useQueryClient();
  const { data } = useTasks();
  const { data: downloads } = useDownloads();
  const { data: seerr } = useSeerr();
  // Downloads count too, because an item shows whether it is being downloaded.
  const stamp =
    data &&
    downloads &&
    seerr !== undefined &&
    [
      seerr?.lastSuccessAt,
      ...data.map((task) => `${task.applicationId}:${task.lastExecution}`),
      ...downloads.map((download) => `${download.id}:${isActive(download)}`),
    ].join();
  const previous = useRef(stamp);
  useEffect(() => {
    // The first time too: a scan may have finished while the rest of the page was loading.
    if (stamp && stamp !== previous.current) {
      const affected = {
        predicate: ({ queryKey: [key] }: Query) =>
          !['tasks', 'downloads', 'releases', 'seerr'].includes(String(key)),
      };
      // A first load that is still under way would otherwise carry on, and bring the old state.
      void client.cancelQueries(affected).then(() => client.invalidateQueries(affected));
    }
    previous.current = stamp;
  }, [client, stamp]);
}

export function useScan() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (options: { applicationId?: number; acceptEmptyLibrary?: boolean }) =>
      request('POST', 'command', { name: 'DiscoveryScan', ...options }),
    onSuccess: () => client.invalidateQueries({ queryKey: ['tasks'] }),
  });
}

export const useHistory = () =>
  useQuery({
    queryKey: ['history'],
    queryFn: () => get<Action[]>('history'),
    refetchInterval: (query) => (query.state.data?.some((row) => row.pending) ? 5000 : false),
  });

export function useSearch() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (findingIds: number[]) => request<Action[]>('POST', 'search', { findingIds }),
    onSuccess: () => client.invalidateQueries({ queryKey: ['history'] }),
  });
}

export interface Source {
  id: number;
  kind: 'prowlarr';
  name: string;
  baseUrl: string;
  enabled: boolean;
}

export const useSources = () =>
  useQuery({ queryKey: ['sources'], queryFn: () => get<Source[]>('source') });

export type NotificationKind = 'discord' | 'ntfy' | 'pushover' | 'webhook';

export interface Notification {
  id: number;
  kind: NotificationKind;
  name: string;
  /** All that is shown of the URL, which can hold a secret. */
  host: string;
  hasToken: boolean;
  enabled: boolean;
  onMissing: boolean;
  onImport: boolean;
  onProblem: boolean;
  lastError: string | null;
}

export const useNotifications = () =>
  useQuery({ queryKey: ['notifications'], queryFn: () => get<Notification[]>('notification') });

export interface Release {
  /** Absent when it can't be grabbed on its own. */
  id: string | null;
  title: string;
  indexer: string;
  protocol: 'usenet' | 'torrent';
  publishedAt: string;
  size: number;
  seeders: number | null;
  quality: string | null;
}

// Every request bothers other people's servers, so never repeat one unasked.
const ASK_ONCE = {
  retry: false,
  staleTime: Infinity,
  gcTime: 0,
  refetchOnWindowFocus: false,
  refetchOnReconnect: false,
} as const;

export const useReleases = (findingId: number, enabled: boolean) =>
  useQuery({
    ...ASK_ONCE,
    queryKey: ['releases', findingId],
    queryFn: () =>
      get<{ releases: Release[]; unrelated: number; problems: string[] }>(
        `release?findingId=${findingId}`
      ),
    enabled,
  });

export function useGrab() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (releaseId: string) => request<Action>('POST', 'release', { releaseId }),
    onSuccess: () => client.invalidateQueries({ queryKey: ['history'] }),
  });
}

export interface StreamSettings {
  channelSearch: boolean;
  sonarrMatch: string | null;
  sonarrReplace: string;
  siteMatch: string | null;
  siteReplace: string;
  require: string | null;
  strictParts: boolean;
  format: string | null;
  subtitles: string[];
  autoSubtitles: boolean;
  cookiesFile: string | null;
  username: string | null;
  password: string | null;
  oldestFirst: boolean;
  offsetMinutes: number;
}

export type SettingsGroup =
  | 'login'
  | 'cookies'
  | 'format'
  | 'order'
  | 'offset'
  | 'subtitles'
  | 'matching'
  | 'parts'
  | 'search';

export type Preference = 'streams' | 'indexers';

export interface StreamInput extends StreamSettings {
  applicationId: number;
  seriesKey: string;
  serviceId: number | null;
  inherit: SettingsGroup[];
  url: string;
  enabled: boolean;
  automatic: boolean;
  prefer: Preference | null;
}

export interface Stream extends StreamInput {
  id: number;
  applicationName: string;
  seriesTitle: string;
  fullUrl: string;
  hasPassword: boolean;
  checkedAt: string | null;
  lastError: string | null;
}

export interface ServiceInput extends StreamSettings {
  title: string;
  url: string | null;
}

export interface Service extends ServiceInput {
  id: number;
  hasPassword: boolean;
}

export interface StreamOptions {
  defaultFormat: string;
  container: string;
  sleepRequests: number;
  downloadDelay: number;
  rateLimitSleep: number;
  exponentialBackoff: boolean;
  backoffMultiplier: number;
  backoffMax: number;
  prefer: Preference;
  headStartHours: number;
  autoSearch: boolean;
}

export interface GeneralSettings {
  scanIntervalMinutes: number;
  logLevel: string;
  stagingDir: string | null;
  streamDomains: string[];
  locked: string[];
}

export interface CookiesFile {
  name: string;
  changedAt: string;
}

export interface ImportReport {
  changes: string[];
  unchanged: string[];
  skipped: string[];
  notes: string[];
  again: boolean;
}

export const useGeneralSettings = () =>
  useQuery({
    queryKey: ['general'],
    queryFn: () => get<GeneralSettings>('system/settings'),
  });

export const useCookies = () =>
  useQuery({
    queryKey: ['streams', 'cookies'],
    queryFn: () => get<CookiesFile[]>('stream/cookies'),
  });

export const useServices = () =>
  useQuery({
    queryKey: ['streams', 'services'],
    queryFn: () => get<Service[]>('stream/service'),
  });

export const useStreamOptions = () =>
  useQuery({
    queryKey: ['streams', 'options'],
    queryFn: () => get<StreamOptions>('stream/options'),
  });

/** The seriesKey of a stream that is for every movie a Radarr lacks. */
export const ALL_MOVIES = 'movies';

export interface Series {
  applicationId: number;
  applicationName: string;
  key: string;
  title: string;
}

export interface StreamTest {
  videos: number;
  examples: string[];
  items: {
    season: number | null;
    episode: number | null;
    year: number | null;
    title: string;
    videos: string[];
  }[];
}

export const useStreams = () =>
  useQuery({ queryKey: ['streams'], queryFn: () => get<Stream[]>('stream') });

export const useSeries = () =>
  useQuery({ queryKey: ['streams', 'series'], queryFn: () => get<Series[]>('stream/series') });

export interface Video {
  id: string;
  title: string;
  url: string;
  duration: number | null;
}

export const useVideos = (findingId: number, enabled: boolean) =>
  useQuery({
    ...ASK_ONCE,
    queryKey: ['releases', 'videos', findingId],
    queryFn: () =>
      get<{ videos: Video[]; checked: number; problem: string | null }>(
        `video?findingId=${findingId}`
      ),
    enabled,
  });

export interface Download {
  id: number;
  applicationName: string;
  title: string;
  videoTitle: string;
  url: string;
  status:
    | 'queued'
    | 'downloading'
    | 'importing'
    | 'ready'
    | 'imported'
    | 'failed'
    | 'cancelled'
    | 'interrupted'
    | 'unknown';
  progress: number | null;
  message: string | null;
  createdAt: string;
  finishedAt: string | null;
  automatic: boolean;
  kept: boolean;
}

export const isActive = (download: Download) =>
  ['queued', 'downloading', 'importing', 'ready'].includes(download.status);

export const useDownloads = () =>
  useQuery({
    queryKey: ['downloads'],
    queryFn: () => get<Download[]>('download'),
    refetchInterval: (query) => (query.state.data?.some(isActive) ? 1000 : 15_000),
  });

export function useDownloadVideo() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (videoId: string) => request<Download>('POST', 'video', { videoId }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['downloads'] });
      void client.invalidateQueries({ queryKey: ['wanted'] });
    },
  });
}

export interface ExclusionChange {
  exclude: boolean;
  days?: number;
  findingIds?: number[];
  groups?: [number, string][];
}

export function useExclude() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ exclude, ...items }: ExclusionChange) =>
      request('POST', exclude ? 'exclusion' : 'exclusion/remove', items),
    onSuccess: () => client.invalidateQueries({ queryKey: ['wanted'] }),
  });
}
