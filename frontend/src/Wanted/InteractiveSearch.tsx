import { faDownload } from '@fortawesome/free-solid-svg-icons';
import { Link } from 'react-router';
import {
  ALL_MOVIES,
  type Finding,
  type Release,
  type Video,
  useDownloadVideo,
  useGrab,
  useReleases,
  useSources,
  useStreamOptions,
  useStreams,
  useVideos,
} from '../api';
import { type Column, Table } from '../Components/Table';
import { Alert, IconButton, Label, Loading, Modal } from '../Components/ui';
import {
  actionStatus,
  episodeNumber,
  formatDuration,
  formatRelative,
  formatSize,
} from '../format';

type Row = Omit<Release, 'id'> & { id: number; offer: string | null };

export function InteractiveSearch({ finding, onClose }: { finding: Finding; onClose: () => void }) {
  const { data: sources } = useSources();
  const { data: streams, isPending: readingStreams } = useStreams();
  const { data: options, isPending: readingOptions } = useStreamOptions();
  const stream = streams?.find(
    (row) =>
      row.enabled &&
      row.applicationId === finding.applicationId &&
      row.seriesKey === (finding.kind === 'movie' ? ALL_MOVIES : finding.groupKey)
  );
  const streamsFirst = (stream?.prefer ?? options?.prefer ?? 'streams') === 'streams';
  const indexers = finding.canSearch && !!sources?.some((source) => source.enabled);
  const name =
    finding.kind === 'episode'
      ? `${finding.groupTitle} - ${episodeNumber(finding)} - ${finding.title}`
      : finding.title;
  const both = finding.canStream && indexers;
  const videos = finding.canStream && (
    <section key="videos">
      {both && <h3>Stream</h3>}
      <Videos finding={finding} />
    </section>
  );
  const releases = indexers && (
    <section key="releases">
      {both && <h3>Indexers</h3>}
      <Releases finding={finding} />
    </section>
  );
  return (
    <Modal title={`Interactive Search - ${name}`} onClose={onClose} wide>
      {readingStreams || readingOptions ? (
        <Loading />
      ) : streamsFirst ? (
        [videos, releases]
      ) : (
        [releases, videos]
      )}
    </Modal>
  );
}

type VideoRow = Omit<Video, 'id'> & { id: number; offer: string };

function Videos({ finding }: { finding: Finding }) {
  const { data, error } = useVideos(finding.id, true);
  const download = useDownloadVideo();
  const columns: Column<VideoRow>[] = [
    {
      key: 'title',
      title: 'Title',
      className: 'wrap release-title',
      render: (row) => (
        <a href={row.url} target="_blank" rel="noreferrer">
          {row.title}
        </a>
      ),
    },
    { key: 'site', title: 'Site', render: (row) => new URL(row.url).hostname.replace(/^www\./, '') },
    { key: 'duration', title: 'Length', render: (row) => formatDuration(row.duration) },
    {
      key: 'actions',
      title: 'Download',
      bare: true,
      render: (row) => (
        <IconButton
          icon={faDownload}
          label={`Download ${row.title}`}
          disabled={download.isPending || !!download.data}
          onClick={() => download.mutate(row.offer)}
        />
      ),
    },
  ];
  return (
    <>
      {!data && !error && (
        <>
          <Loading />
          <p className="muted">Reading the videos of this stream. A large channel takes a while.</p>
        </>
      )}
      {error && <Alert tone="danger">{error.message}</Alert>}
      {download.error && <Alert tone="danger">{download.error.message}</Alert>}
      {download.data && (
        <Alert tone="success">
          Added to the <Link to="/activity/queue">queue</Link>. {finding.applicationName} will be
          asked to import it once it is downloaded and checked.
        </Alert>
      )}
      {data?.problem && <Alert tone="warning">{data.problem}</Alert>}
      {data?.videos.length === 0 && (
        <Alert tone="info">
          None of the {data.checked} videos match this title. If one should, adjust the rules under
          Settings &gt; Streams.
        </Alert>
      )}
      {!!data?.videos.length && (
        <Table
          caption="Videos"
          columns={columns}
          rows={data.videos.map(({ id, ...row }, index) => ({ ...row, offer: id, id: index }))}
        />
      )}
    </>
  );
}

function Releases({ finding }: { finding: Finding }) {
  const { data, error } = useReleases(finding.id, true);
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
  return (
    <>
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
    </>
  );
}
