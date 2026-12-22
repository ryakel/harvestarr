import { faDownload } from '@fortawesome/free-solid-svg-icons';
import { type Finding, type Release, useGrab, useReleases } from '../api';
import { type Column, Table } from '../Components/Table';
import { Alert, IconButton, Label, Loading, Modal } from '../Components/ui';
import { actionStatus, episodeNumber, formatRelative, formatSize } from '../format';

type Row = Omit<Release, 'id'> & { id: number; offer: string | null };

export function InteractiveSearch({ finding, onClose }: { finding: Finding; onClose: () => void }) {
  const { data, error } = useReleases(finding.id);
  const grab = useGrab();
  const app = finding.applicationName;
  const done = grab.data?.status === 'sent' || grab.data?.status === 'unknown';
  const columns: Column<Row>[] = [
    {
      key: 'protocol',
      title: 'Source',
      render: (row) => (
        <Label tone={row.protocol === 'torrent' ? 'success' : 'info'}>
          {row.protocol === 'torrent' ? 'Torrent' : 'Usenet'}
        </Label>
      ),
    },
    { key: 'age', title: 'Age', render: (row) => formatRelative(row.publishedAt) },
    { key: 'title', title: 'Title', className: 'wrap release-title', render: (row) => row.title },
    { key: 'indexer', title: 'Indexer', render: (row) => row.indexer },
    { key: 'size', title: 'Size', render: (row) => formatSize(row.size) },
    { key: 'seeders', title: 'Seeders', render: (row) => row.seeders ?? '' },
    { key: 'quality', title: 'Quality', render: (row) => row.quality },
    {
      key: 'actions',
      title: 'Grab',
      bare: true,
      render: (row) =>
        row.offer ? (
          <IconButton
            icon={faDownload}
            label={`Grab ${row.title}`}
            disabled={grab.isPending || done}
            onClick={() => grab.mutate(row.offer!)}
          />
        ) : (
          <Label>Has Other Episodes</Label>
        ),
    },
  ];
  const name =
    finding.kind === 'episode'
      ? `${finding.groupTitle} - ${episodeNumber(finding)} - ${finding.title}`
      : finding.title;
  return (
    <Modal title={`Interactive Search - ${name}`} onClose={onClose} wide>
      {!data && !error && (
        <>
          <Loading />
          <p className="muted">Asking every indexer. This can take a minute.</p>
        </>
      )}
      {error && <Alert tone="danger">{error.message}</Alert>}
      {grab.error && <Alert tone="danger">{grab.error.message}</Alert>}
      {grab.data && (
        <Alert tone={actionStatus(grab.data).tone}>
          {app}: {grab.data.message}
        </Alert>
      )}
      {data && !finding.monitored && (
        <Alert tone="warning">
          {app} declines releases for items it doesn't monitor. Turn on monitoring there first.
        </Alert>
      )}
      {data?.problems.map((problem) => (
        <Alert key={problem} tone="warning">
          {problem}
        </Alert>
      ))}
      {data?.releases.length === 0 && <Alert tone="info">No matching releases found</Alert>}
      {!!data?.releases.length && (
        <Table
          caption="Releases"
          columns={columns}
          rows={data.releases.map(({ id, ...row }, index) => ({ ...row, offer: id, id: index }))}
        />
      )}
      {!!data?.unrelated && (
        <p className="muted">
          {data.unrelated} other {data.unrelated === 1 ? 'result' : 'results'} left out, because{' '}
          {app} reads {data.unrelated === 1 ? 'it' : 'them'} as something else.
        </p>
      )}
    </Modal>
  );
}
