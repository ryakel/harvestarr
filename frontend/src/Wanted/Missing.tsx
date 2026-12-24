import {
  faArrowsRotate,
  faBan,
  faCircleQuestion,
  faClock,
  faFilter,
  faMagnifyingGlass,
  faRotateLeft,
  faTableColumns,
  faUser,
} from '@fortawesome/free-solid-svg-icons';
import { useDeferredValue, useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router';
import {
  type Finding,
  useApplications,
  useExclude,
  useHealth,
  useScan,
  useSearch,
  useSeerr,
  useSources,
  useTasks,
  useWanted,
} from '../api';
import { type Column, Pager, type Sort, Table, TableOptions } from '../Components/Table';
import {
  Alert,
  type Choice,
  IconButton,
  Label,
  Loading,
  Monitored,
  PageContent,
  Toolbar,
  ToolbarButton,
  ToolbarMenu,
} from '../Components/ui';
import { actionStatus, episodeNumber, formatDate, formatRelative, releaseDay, statusOf } from '../format';
import { useStored } from '../preferences';
import { FindingDetails } from './FindingDetails';
import { InteractiveSearch } from './InteractiveSearch';
import { Snooze, type Snoozing } from './Snooze';

const FILTERS: Choice[] = [
  { value: 'wanted', label: 'Wanted Now' },
  { value: 'monitored', label: 'Monitored' },
  { value: 'unmonitored', label: 'Unmonitored' },
  { value: 'upcoming', label: 'Not Yet Available' },
  { value: 'attention', label: 'Needs Attention' },
  { value: 'excluded', label: 'Excluded or Snoozed' },
  { value: 'all', label: 'All' },
];

const status = (row: Finding) => {
  const { text, tone } = statusOf(row);
  return (
    <>
      <Label tone={tone}>{text}</Label>
      {row.snoozedUntil && <Label>Snoozed Until {formatDate(row.snoozedUntil)}</Label>}
      {!row.identityConfirmed && <Label tone="warning">Uncertain Match</Label>}
    </>
  );
};

const monitoredColumn: Column<Finding> = {
  key: 'monitored',
  title: 'Monitored',
  bare: true,
  fixed: true,
  className: 'cell-icon',
  render: (row) => <Monitored value={row.monitored} />,
};
const sharedColumns: Column<Finding>[] = [
  { key: 'status', title: 'Status', render: status },
  {
    key: 'application',
    title: 'Application',
    hiddenByDefault: true,
    render: (row) => row.applicationName,
  },
  {
    key: 'firstSeen',
    title: 'First Seen',
    sortKey: 'firstSeenAt',
    hiddenByDefault: true,
    render: (row) => formatRelative(row.firstSeenAt),
  },
  {
    key: 'requestedBy',
    title: 'Requested By',
    hiddenByDefault: true,
    render: (row) => row.requestedBy.join(', '),
  },
];

const COLUMNS: Record<'movie' | 'episode', (open: (row: Finding) => void) => Column<Finding>[]> = {
  movie: (open) => [
    monitoredColumn,
    {
      key: 'title',
      title: 'Movie Title',
      sortKey: 'title',
      fixed: true,
      render: (row) => (
        <button type="button" className="link" onClick={() => open(row)}>
          {row.title}
        </button>
      ),
    },
    { key: 'year', title: 'Year', sortKey: 'year', render: (row) => row.year ?? '' },
    {
      key: 'collection',
      title: 'Collection',
      sortKey: 'groupTitle',
      render: (row) => row.groupTitle,
    },
    {
      key: 'reason',
      title: 'Reason',
      render: (row) => (row.reason === 'notInLibrary' ? 'Not in Radarr' : 'No movie file'),
    },
    {
      key: 'releaseDate',
      title: 'Release Date',
      sortKey: 'releaseDate',
      hiddenByDefault: true,
      render: (row) => formatDate(releaseDay(row)),
    },
    ...sharedColumns,
  ],
  episode: (open) => [
    monitoredColumn,
    { key: 'series', title: 'Series Title', sortKey: 'title', fixed: true, render: (row) => row.groupTitle },
    {
      key: 'episode',
      title: 'Episode',
      sortKey: 'episode',
      render: (row) => (
        <>
          {episodeNumber(row)} {row.season === 0 && <Label>Special</Label>}
        </>
      ),
    },
    {
      key: 'title',
      title: 'Episode Title',
      sortKey: 'episodeTitle',
      fixed: true,
      render: (row) => (
        <button type="button" className="link" onClick={() => open(row)}>
          {row.title}
        </button>
      ),
    },
    {
      key: 'airDate',
      title: 'Air Date',
      sortKey: 'releaseDate',
      render: (row) => formatDate(releaseDay(row)),
    },
    ...sharedColumns,
  ],
};

const SEARCH_LIMIT = 20; // the API's limit

const DEFAULT_SORT: Record<'movie' | 'episode', Sort> = {
  movie: { key: 'title', direction: 'ascending' },
  episode: { key: 'releaseDate', direction: 'descending' },
};

export function Missing({ kind }: { kind: 'movie' | 'episode' }) {
  const noun = kind === 'movie' ? 'movies' : 'episodes';
  // Not remembered: a visit starts with what can be acted on now.
  const [filter, setFilter] = useState('wanted');
  const [sort, setSort] = useStored(`${kind}.sort`, DEFAULT_SORT[kind]);
  const [pageSize, setPageSize] = useStored(`${kind}.pageSize`, 20);
  const [specials, setSpecials] = useStored(`${kind}.specials`, true);
  const [open, setOpen] = useState<Finding | null>(null);
  const { data: seerr } = useSeerr();
  const allColumns = useMemo(() => COLUMNS[kind](setOpen), [kind]);
  const [hidden, setHidden] = useStored(
    `${kind}.hiddenColumns`,
    allColumns.filter((column) => column.hiddenByDefault).map((column) => column.key)
  );
  const shownColumns = allColumns.filter((column) => seerr || column.key !== 'requestedBy');
  const [search, setSearch] = useState('');
  const query = useDeferredValue(search.trim());
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [options, setOptions] = useState(false);

  const { data, error, isFetching } = useWanted(kind, {
    page,
    pageSize,
    sortKey: sort.key,
    sortDirection: sort.direction,
    filter,
    query,
    specials: kind === 'episode' ? specials : undefined,
  });
  const { data: tasks } = useTasks();
  const scan = useScan();
  const exclude = useExclude();
  const [snoozing, setSnoozing] = useState<Snoozing | null>(null);
  const searching = useSearch();
  const [browsing, setBrowsing] = useState<Finding | null>(null);
  const { data: sources } = useSources();
  const canBrowse = sources?.some((source) => source.enabled);
  const { data: applications } = useApplications();
  const searchable = applications?.some(
    (app) => app.allowSearch && app.kind === (kind === 'movie' ? 'radarr' : 'sonarr')
  );
  const toSearch =
    data?.records
      .filter((row) => selected.has(row.id) && row.canSearch && !row.excluded)
      .map((row) => row.id) ?? [];
  const showingExcluded = filter === 'excluded';

  // A new view starts at its first page; never act on rows no longer shown.
  useEffect(() => {
    setPage(1);
  }, [filter, query, pageSize, specials, sort]);
  useEffect(() => setSelected(new Set()), [filter, query, pageSize, specials, sort, page]);
  const pages = data ? Math.max(1, Math.ceil(data.totalRecords / pageSize)) : 1;
  useEffect(() => {
    if (data && data.page === page && page > pages) {
      setPage(pages);
    }
  }, [data, page, pages]);

  const change = (ids: number[], exclusion: boolean) =>
    exclude.mutate(
      { exclude: exclusion, findingIds: ids },
      { onSuccess: () => setSelected(new Set()) }
    );

  const columns: Column<Finding>[] = [
    ...shownColumns.filter((column) => !hidden.includes(column.key)),
    {
      key: 'actions',
      title: 'Actions',
      bare: true,
      className: 'cell-actions',
      render: (row) => (
        <>
          {row.canSearch && !row.excluded && (
            <IconButton
              icon={faMagnifyingGlass}
              label={`Search for ${row.title}`}
              onClick={() => searching.mutate([row.id])}
              disabled={searching.isPending}
            />
          )}
          {!row.excluded && (row.canStream || (row.canSearch && canBrowse)) && (
            <IconButton
              icon={faUser}
              label={`Interactive search for ${row.title}`}
              onClick={() => setBrowsing(row)}
            />
          )}
          <IconButton
            icon={faCircleQuestion}
            label={`Why is ${row.title} missing?`}
            onClick={() => setOpen(row)}
          />
          {!row.excluded && (
            <IconButton
              icon={faClock}
              label={`Snooze ${row.title}`}
              onClick={() => setSnoozing({ title: row.title, findingIds: [row.id] })}
            />
          )}
          <IconButton
            icon={row.excluded ? faRotateLeft : faBan}
            label={row.excluded ? `Restore ${row.title}` : `Exclude ${row.title}`}
            onClick={() => change([row.id], !row.excluded)}
            disabled={exclude.isPending}
          />
        </>
      ),
    },
  ];

  return (
    <PageContent
      title={kind === 'movie' ? 'Missing Movies' : 'Missing Episodes'}
      toolbar={
        <Toolbar
          left={
            <>
              <ToolbarButton
                icon={faArrowsRotate}
                label="Scan Now"
                busy={scan.isPending || tasks?.some((task) => task.running)}
                onClick={() => scan.mutate({})}
              />
              <span className="toolbar-separator" />
              {searchable && (
                <ToolbarButton
                  icon={faMagnifyingGlass}
                  label="Search"
                  detail="Selected"
                  disabled={toSearch.length === 0 || toSearch.length > SEARCH_LIMIT}
                  busy={searching.isPending}
                  onClick={() => searching.mutate(toSearch, { onSuccess: () => setSelected(new Set()) })}
                />
              )}
              {!showingExcluded && (
                <ToolbarButton
                  icon={faClock}
                  label="Snooze"
                  detail="Selected"
                  disabled={selected.size === 0}
                  onClick={() =>
                    setSnoozing({
                      title: selected.size === 1 ? '1 Item' : `${selected.size} Items`,
                      findingIds: [...selected],
                    })
                  }
                />
              )}
              <ToolbarButton
                icon={showingExcluded ? faRotateLeft : faBan}
                label={showingExcluded ? 'Restore' : 'Exclude'}
                detail="Selected"
                disabled={selected.size === 0}
                busy={exclude.isPending}
                onClick={() => change([...selected], !showingExcluded)}
              />
            </>
          }
          right={
            <>
              <ToolbarButton icon={faTableColumns} label="Options" onClick={() => setOptions(true)} />
              <ToolbarMenu
                icon={faFilter}
                label="Filter"
                choices={FILTERS}
                value={filter}
                changed={filter !== 'wanted'}
                onChange={setFilter}
              />
            </>
          }
        />
      }
    >
      <div className="search-row">
        <input
          type="search"
          placeholder={kind === 'movie' ? 'Search movies or collections' : 'Search series or episodes'}
          aria-label={`Search missing ${noun}`}
          value={search}
          onChange={(event) => setSearch(event.target.value)}
        />
        {kind === 'episode' && (
          <label className="check">
            <input
              type="checkbox"
              checked={specials}
              onChange={(event) => setSpecials(event.target.checked)}
            />
            Include Specials
          </label>
        )}
        <span className="muted">Showing: {FILTERS.find((item) => item.value === filter)?.label}</span>
      </div>
      {exclude.error && <Alert tone="danger">{exclude.error.message}</Alert>}
      {toSearch.length > SEARCH_LIMIT && (
        <Alert tone="warning">
          Search for up to {SEARCH_LIMIT} at a time. Each one queries every indexer.
        </Alert>
      )}
      {searching.error && <Alert tone="danger">{searching.error.message}</Alert>}
      {searching.data?.map((action) => (
        <Alert key={action.id} tone={actionStatus(action).tone}>
          <strong>{action.title}</strong>: {actionStatus(action).text}. {action.message}
        </Alert>
      ))}
      {scan.error && <Alert tone="danger">{scan.error.message}</Alert>}
      {error && <Alert tone="danger">Error loading missing items: {error.message}</Alert>}
      {!data && !error && <Loading />}
      {data && data.totalRecords === 0 && (
        <Empty noun={noun} filtered={query !== '' || filter !== 'wanted' || !specials} />
      )}
      {data && data.totalRecords > 0 && (
        <>
          <Table
            caption={`Missing ${noun}`}
            columns={columns}
            rows={data.records}
            sort={sort}
            onSort={setSort}
            selected={selected}
            onSelect={setSelected}
            rowLabel={(row) => row.title}
          />
          <Pager
            page={page}
            pageSize={pageSize}
            total={data.totalRecords}
            fetching={isFetching}
            onPage={setPage}
          />
        </>
      )}
      {browsing && <InteractiveSearch finding={browsing} onClose={() => setBrowsing(null)} />}
      {snoozing && (
        <Snooze
          items={snoozing}
          onClose={() => setSnoozing(null)}
          onDone={() => setSelected(new Set())}
        />
      )}
      {open && <FindingDetails finding={open} onClose={() => setOpen(null)} />}
      {options && (
        <TableOptions
          columns={shownColumns}
          hidden={hidden}
          pageSize={pageSize}
          onHidden={setHidden}
          onPageSize={setPageSize}
          onClose={() => setOptions(false)}
        />
      )}
    </PageContent>
  );
}

/** "Nothing missing" is only claimed when there is a good scan behind it. */
export function Empty(props: { noun: string; filtered: boolean; empty?: string }) {
  const { noun, filtered, empty } = props;
  const { data: applications } = useApplications();
  const { data: health } = useHealth();
  const kind = noun === 'episodes' ? 'sonarr' : 'radarr';
  const relevant = applications?.filter((app) => app.kind === kind && app.enabled) ?? [];
  if (!applications || !health) {
    return <Loading />;
  }
  if (relevant.length === 0) {
    return (
      <Alert tone="info">
        No {kind === 'sonarr' ? 'Sonarr' : 'Radarr'} application is connected.{' '}
        <Link to="/settings/applications">Add one</Link> to find missing {noun}.
      </Alert>
    );
  }
  if (relevant.some((app) => !app.lastSuccessAt)) {
    return (
      <Alert tone="warning">
        The first scan has not finished yet. See <Link to="/system/tasks">Tasks</Link> or{' '}
        <Link to="/system/status">Status</Link>.
      </Alert>
    );
  }
  return (
    <Alert tone="info">
      {filtered
        ? 'All results are hidden by the applied filter'
        : empty
          ? empty
        : noun === 'collections'
          ? 'No incomplete collections'
          : `No monitored, released ${noun} are missing`}
    </Alert>
  );
}
