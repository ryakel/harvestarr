import {
  faArrowsRotate,
  faEye,
  faFilter,
  faPlus,
  faSort,
} from '@fortawesome/free-solid-svg-icons';
import { useDeferredValue, useEffect, useState } from 'react';
import { type LibraryItem, urlBase, useLibrary, useManaged, useScan, useTasks } from '../api';
import { type Column, Pager, type Sort, Table } from '../Components/Table';
import {
  Alert,
  type Choice,
  Label,
  Loading,
  Monitored,
  PageContent,
  Toolbar,
  ToolbarButton,
  ToolbarMenu,
} from '../Components/ui';
import { formatDate, libraryStatus } from '../format';
import { useStored } from '../preferences';
import { Empty } from '../Wanted/Missing';
import { AddItem } from './AddItem';
import { ItemDetails } from './ItemDetails';

const FILTERS: Choice[] = [
  { value: 'all', label: 'All' },
  { value: 'missing', label: 'Missing' },
  { value: 'complete', label: 'Nothing Missing' },
  { value: 'monitored', label: 'Monitored' },
  { value: 'unmonitored', label: 'Unmonitored' },
];
const VIEWS: Choice[] = [
  { value: 'posters', label: 'Posters' },
  { value: 'table', label: 'Table' },
];
const SORTS: Choice[] = [
  { value: 'title', label: 'Title' },
  { value: 'added', label: 'Recently Added' },
  { value: 'year', label: 'Newest' },
  { value: 'missing', label: 'Most Missing' },
];
const PAGE_SIZE = 60;
const BY_TITLE: Sort = { key: 'title', direction: 'ascending' };

const progress = (item: LibraryItem) => `${item.owned} / ${item.total}`;

const columns = (
  kind: 'movie' | 'series',
  open: (item: LibraryItem) => void
): Column<LibraryItem>[] => [
  {
    key: 'monitored',
    title: 'Monitored',
    bare: true,
    className: 'cell-icon',
    render: (item) => <Monitored value={item.monitored} />,
  },
  {
    key: 'title',
    title: kind === 'movie' ? 'Movie Title' : 'Series Title',
    sortKey: 'title',
    render: (item) => (
      <button type="button" className="link" onClick={() => open(item)}>
        {item.title}
      </button>
    ),
  },
  { key: 'year', title: 'Year', sortKey: 'year', render: (item) => item.year ?? '' },
  ...(kind === 'series'
    ? [{ key: 'episodes', title: 'Episodes', render: progress } satisfies Column<LibraryItem>]
    : []),
  {
    key: 'added',
    title: 'Added',
    sortKey: 'added',
    render: (item) => formatDate(item.addedAt),
  },
  {
    key: 'status',
    title: 'Status',
    sortKey: 'missing',
    render: (item) => <Label tone={libraryStatus(item).tone}>{libraryStatus(item).text}</Label>,
  },
];

export function Library({ kind }: { kind: 'movie' | 'series' }) {
  const [filter, setFilter] = useState('all');
  const [view, setView] = useStored(`library.${kind}.view`, 'posters');
  const [sort, setSort] = useStored(`library.${kind}.sort`, BY_TITLE);
  const [search, setSearch] = useState('');
  const query = useDeferredValue(search.trim());
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<LibraryItem | null>(null);
  const { data, error, isFetching } = useLibrary({
    kind,
    page,
    pageSize: PAGE_SIZE,
    sortKey: sort.key,
    sortDirection: sort.direction,
    filter,
    query,
  });
  const managed = useManaged(kind === 'movie' ? 'radarr' : 'sonarr');
  const [adding, setAdding] = useState(false);
  const { data: tasks } = useTasks();
  const scan = useScan();
  useEffect(() => setPage(1), [filter, query, sort]);
  const pages = data ? Math.max(1, Math.ceil(data.totalRecords / PAGE_SIZE)) : 1;
  useEffect(() => {
    if (data && data.page === page && page > pages) {
      setPage(pages);
    }
  }, [data, page, pages]);
  const noun = kind === 'movie' ? 'movies' : 'series';

  return (
    <PageContent
      title={kind === 'movie' ? 'Movies' : 'Series'}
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
              {managed.length > 0 && (
                <ToolbarButton
                  icon={faPlus}
                  label={kind === 'movie' ? 'Add Movie' : 'Add Series'}
                  onClick={() => setAdding(true)}
                />
              )}
            </>
          }
          right={
            <>
              <ToolbarMenu
                icon={faEye}
                label="View"
                choices={VIEWS}
                value={view}
                onChange={setView}
              />
              <ToolbarMenu
                icon={faSort}
                label="Sort"
                choices={SORTS}
                value={sort.key}
                changed={sort.key !== 'title'}
                onChange={(key) =>
                  setSort({ key, direction: key === 'title' ? 'ascending' : 'descending' })
                }
              />
              <ToolbarMenu
                icon={faFilter}
                label="Filter"
                choices={FILTERS}
                value={filter}
                changed={filter !== 'all'}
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
          placeholder={`Search ${noun}`}
          aria-label={`Search ${noun}`}
          value={search}
          onChange={(event) => setSearch(event.target.value)}
        />
        <span className="muted">
          Showing: {FILTERS.find((item) => item.value === filter)?.label}
        </span>
      </div>
      {scan.error && <Alert tone="danger">{scan.error.message}</Alert>}
      {error && <Alert tone="danger">Error loading the library: {error.message}</Alert>}
      {!data && !error && <Loading />}
      {data && data.totalRecords === 0 && (
        <Empty
          noun={kind === 'movie' ? 'movies' : 'episodes'}
          filtered={query !== '' || filter !== 'all'}
          empty={`${kind === 'movie' ? 'Radarr has no movies' : 'Sonarr has no series'}`}
        />
      )}
      {data && data.totalRecords > 0 && (
        <>
          {view === 'table' ? (
            <Table
              caption={kind === 'movie' ? 'Movies' : 'Series'}
              columns={columns(kind, setOpen)}
              rows={data.records}
              sort={sort}
              onSort={setSort}
            />
          ) : (
            <ul className="posters">
              {data.records.map((item) => (
                <li key={item.id}>
                  <Poster item={item} onOpen={() => setOpen(item)} />
                </li>
              ))}
            </ul>
          )}
          <Pager
            page={page}
            pageSize={PAGE_SIZE}
            total={data.totalRecords}
            fetching={isFetching}
            onPage={setPage}
          />
        </>
      )}
      {adding && <AddItem applications={managed} onClose={() => setAdding(false)} />}
      {open && <ItemDetails item={open} onClose={() => setOpen(null)} />}
    </PageContent>
  );
}

function Poster({ item, onOpen }: { item: LibraryItem; onOpen: () => void }) {
  const [broken, setBroken] = useState<string | null>(null);
  const { text, tone } = libraryStatus(item);
  const released = item.owned + item.missing;
  return (
    <button
      type="button"
      className={`poster ${item.monitored ? '' : 'unmonitored'}`}
      onClick={onOpen}
    >
      <span className="poster-image">
        {item.poster && broken !== item.poster ? (
          <img
            src={`${urlBase}/api/v1/${item.poster}`}
            alt=""
            loading="lazy"
            onError={() => setBroken(item.poster)}
          />
        ) : (
          <span className="poster-blank" aria-hidden="true">
            {item.title}
          </span>
        )}
      </span>
      {item.kind === 'series' && (
        <progress
          value={item.owned}
          max={released || 1}
          aria-label={`${item.owned} of ${released} released episodes`}
        />
      )}
      <span className="poster-title">{item.title}</span>
      <span className="poster-status">
        <Label tone={tone}>{text}</Label>
        {!item.monitored && <Label>Unmonitored</Label>}
      </span>
    </button>
  );
}
