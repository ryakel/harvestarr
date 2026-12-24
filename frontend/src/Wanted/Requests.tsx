import { faArrowsRotate, faFilter } from '@fortawesome/free-solid-svg-icons';
import { useEffect, useState } from 'react';
import { Link } from 'react-router';
import {
  type Finding,
  type MediaRequest,
  useRequests,
  useScan,
  useSeerr,
  useTasks,
} from '../api';
import { type Column, Pager, Table } from '../Components/Table';
import {
  Alert,
  Label,
  Loading,
  PageContent,
  Toolbar,
  ToolbarButton,
  ToolbarMenu,
} from '../Components/ui';
import { formatDate, requestStatus } from '../format';
import { FindingDetails } from './FindingDetails';

const FILTERS = [
  { value: 'waiting', label: 'Not Arrived' },
  { value: 'all', label: 'All' },
];
const PAGE_SIZE = 20;

const nameOf = (row: MediaRequest) =>
  row.title ?? `${row.kind === 'movie' ? 'Movie' : 'Series'} ${row.tmdbId} on TMDB`;

const columns = (open: (finding: Finding) => void): Column<MediaRequest>[] => [
  {
    key: 'title',
    title: 'Title',
    render: (row) => (
      <>
        <a href={row.link} target="_blank" rel="noreferrer">
          {nameOf(row)}
        </a>{' '}
        {row.year && <span className="muted">{row.year}</span>}{' '}
        {row.is4K && <Label>4K</Label>}
        {row.seasons.length > 0 && (
          <Label>
            {row.seasons.length === 1 ? 'Season' : 'Seasons'} {row.seasons.join(', ')}
          </Label>
        )}
      </>
    ),
  },
  { key: 'person', title: 'Requested By', render: (row) => row.requestedBy },
  { key: 'date', title: 'Requested', render: (row) => formatDate(row.requestedAt) },
  {
    key: 'status',
    title: 'Status',
    render: (row) => {
      const { text, tone } = requestStatus(row);
      return <Label tone={tone}>{text}</Label>;
    },
  },
  {
    key: 'explanation',
    title: 'What Happened',
    className: 'cell-wide',
    render: ({ explanation, finding }) => (
      <>
        {explanation}{' '}
        {finding && (
          <button
            type="button"
            className="link"
            aria-label={`Why is ${finding.title} missing?`}
            onClick={() => open(finding)}
          >
            Why?
          </button>
        )}
      </>
    ),
  },
];

export function Requests() {
  const [filter, setFilter] = useState('waiting');
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<Finding | null>(null);
  const { data: seerr } = useSeerr();
  const { data, error, isFetching } = useRequests(filter, page, PAGE_SIZE);
  const { data: tasks } = useTasks();
  const scan = useScan();
  useEffect(() => {
    // The last page can disappear when requests arrive.
    if (data && data.page === page && page > 1 && data.records.length === 0) {
      setPage(1);
    }
  }, [data, page]);

  return (
    <PageContent
      title="Requests"
      toolbar={
        <Toolbar
          left={
            <ToolbarButton
              icon={faArrowsRotate}
              label="Scan Now"
              busy={scan.isPending || tasks?.some((task) => task.running)}
              onClick={() => scan.mutate({})}
            />
          }
          right={
            <ToolbarMenu
              icon={faFilter}
              label="Filter"
              choices={FILTERS}
              value={filter}
              changed={filter !== 'waiting'}
              onChange={(value) => {
                setPage(1);
                setFilter(value);
              }}
            />
          }
        />
      }
    >
      {seerr === null && (
        <Alert tone="info">
          Seerr (formerly Overseerr) is not connected. <Link to="/settings/applications">Connect it</Link> to see who
          asked for what, and which requests never arrived.
        </Alert>
      )}
      {seerr?.lastError && (
        <Alert tone="warning">
          Seerr could not be read: {seerr.lastError}.{' '}
          {seerr.lastSuccessAt && 'These are the requests from the last time it worked.'}
        </Alert>
      )}
      {error && <Alert tone="danger">Error loading requests: {error.message}</Alert>}
      {((!data && !error) || (seerr && !seerr.lastSuccessAt && !seerr.lastError)) && <Loading />}
      {seerr?.lastSuccessAt && data?.totalRecords === 0 && (
        <Alert tone="info">
          {filter === 'waiting' ? 'Every request has arrived' : 'Nobody has requested anything yet'}
        </Alert>
      )}
      {data && data.totalRecords > 0 && (
        <>
          <Table caption="Requests" columns={columns(setOpen)} rows={data.records} />
          <Pager
            page={page}
            pageSize={PAGE_SIZE}
            total={data.totalRecords}
            fetching={isFetching}
            onPage={setPage}
          />
        </>
      )}
      {open && <FindingDetails finding={open} onClose={() => setOpen(null)} />}
    </PageContent>
  );
}
