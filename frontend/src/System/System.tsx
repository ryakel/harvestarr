import { FontAwesomeIcon } from '@fortawesome/react-fontawesome';
import { faArrowsRotate, faCircleExclamation, faTriangleExclamation } from '@fortawesome/free-solid-svg-icons';
import { useState } from 'react';
import { type Health, type ScanEvent, type Task, useEvents, useHealth, useScan, useStatus, useTasks } from '../api';
import { type Column, Table } from '../Components/Table';
import { Alert, IconButton, Label, Loading, Modal, PageContent } from '../Components/ui';
import { formatRelative } from '../format';

export function Status() {
  const { data: health, error } = useHealth();
  const { data: status } = useStatus();
  const scan = useScan();
  const [held, setHeld] = useState<Health | null>(null);
  const columns: Column<Health & { id: number }>[] = [
    {
      key: 'type',
      title: 'Severity',
      bare: true,
      className: 'cell-icon',
      render: (row) => (
        <span role="img" aria-label={row.type} title={row.type}>
          <FontAwesomeIcon
            icon={row.type === 'error' ? faCircleExclamation : faTriangleExclamation}
            className={row.type === 'error' ? 'text-danger' : 'text-warning'}
          />
        </span>
      ),
    },
    { key: 'message', title: 'Message', className: 'wrap', render: (row) => row.message },
    {
      key: 'actions',
      title: 'Actions',
      render: (row) =>
        row.emptyLibraryHeld ? (
          <button type="button" className="button" onClick={() => setHeld(row)}>
            It really is empty
          </button>
        ) : (
          row.applicationId !== null && (
            <IconButton
              icon={faArrowsRotate}
              label="Try again"
              onClick={() => scan.mutate({ applicationId: row.applicationId! })}
            />
          )
        ),
    },
  ];
  return (
    <PageContent title="Status">
      <h2 className="section-title">Health</h2>
      {error && <Alert tone="danger">{error.message}</Alert>}
      {!health && !error && <Loading />}
      {health?.length === 0 && <p>No issues with your configuration</p>}
      {!!health?.length && (
        <Table caption="Health" columns={columns} rows={health.map((row, id) => ({ ...row, id }))} />
      )}
      <h2 className="section-title">About</h2>
      {status && (
        <dl className="about">
          <dt>Version</dt>
          <dd>{status.version}</dd>
          <dt>Config Directory</dt>
          <dd>{status.configDirectory}</dd>
          <dt>Mode</dt>
          <dd>{status.demo ? 'Demo, synthetic data' : 'Discovery'}</dd>
          <dt>License</dt>
          <dd>GPL-3.0</dd>
        </dl>
      )}
      {held && (
        <Modal
          title="Accept an empty library?"
          onClose={() => setHeld(null)}
          footer={
            <>
              <button type="button" className="button" onClick={() => setHeld(null)}>
                Cancel
              </button>
              <button
                type="button"
                className="button button-danger"
                onClick={() => {
                  scan.mutate({ applicationId: held.applicationId!, acceptEmptyLibrary: true });
                  setHeld(null);
                }}
              >
                Clear Results
              </button>
            </>
          }
        >
          <p>{held.message}.</p>
          <p>
            Harvestarr kept its last results because an empty answer usually means a problem. Only
            continue if you emptied this library yourself. Your exclusions are kept.
          </p>
        </Modal>
      )}
    </PageContent>
  );
}

const duration = (seconds: number | null) =>
  seconds === null ? '' : seconds < 1 ? '< 1s' : `${Math.round(seconds)}s`;

const STATUS_TONE = { running: 'info', success: 'success', failed: 'danger', interrupted: 'warning' } as const;

export function Tasks() {
  const { data, error } = useTasks();
  const scan = useScan();
  const columns: Column<Task & { id: number }>[] = [
    { key: 'name', title: 'Name', render: (row) => row.name },
    { key: 'interval', title: 'Interval', render: (row) => `${row.intervalMinutes} minutes` },
    { key: 'last', title: 'Last Execution', render: (row) => formatRelative(row.lastExecution) },
    { key: 'duration', title: 'Last Duration', render: (row) => duration(row.lastDurationSeconds) },
    { key: 'next', title: 'Next Execution', render: (row) => formatRelative(row.nextExecution, 'now') },
    {
      key: 'run',
      title: 'Run',
      bare: true,
      className: 'cell-actions',
      render: (row) => (
        <IconButton
          icon={faArrowsRotate}
          label={`Run ${row.name}`}
          spin={row.running}
          disabled={row.running}
          onClick={() => scan.mutate({ applicationId: row.applicationId })}
        />
      ),
    },
  ];
  return (
    <PageContent title="Tasks">
      <h2 className="section-title">Scheduled</h2>
      {error && <Alert tone="danger">{error.message}</Alert>}
      {!data && !error && <Loading />}
      {data?.length === 0 && <Alert tone="info">Tasks appear once an application is connected</Alert>}
      {!!data?.length && (
        <Table
          caption="Scheduled tasks"
          columns={columns}
          rows={data.map((row) => ({ ...row, id: row.applicationId }))}
        />
      )}
    </PageContent>
  );
}

export function Events() {
  const { data, error } = useEvents();
  const columns: Column<ScanEvent>[] = [
    { key: 'time', title: 'Time', render: (row) => new Date(row.startedAt).toLocaleString() },
    { key: 'app', title: 'Application', render: (row) => row.applicationName },
    { key: 'trigger', title: 'Trigger', render: (row) => ({ manual: 'Manual', import: 'After Import' })[row.trigger] ?? 'Scheduled' },
    {
      key: 'status',
      title: 'Result',
      render: (row) => (
        <Label tone={STATUS_TONE[row.status]}>
          {row.status[0]!.toUpperCase() + row.status.slice(1)}
        </Label>
      ),
    },
    {
      key: 'message',
      title: 'Message',
      className: 'wrap',
      render: (row) =>
        row.message ??
        (row.status === 'success'
          ? `${row.openFindings} missing, ${row.added} new, ${row.resolved} resolved`
          : ''),
    },
  ];
  return (
    <PageContent title="Events">
      {error && <Alert tone="danger">{error.message}</Alert>}
      {!data && !error && <Loading />}
      {data?.length === 0 && <Alert tone="info">No scans yet</Alert>}
      {!!data?.length && <Table caption="Events" columns={columns} rows={data} />}
    </PageContent>
  );
}
