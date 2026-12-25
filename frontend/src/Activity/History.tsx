import { type Action, useHistory } from '../api';
import { type Column, Table } from '../Components/Table';
import { Alert, Label, Loading, PageContent } from '../Components/ui';
import { actionStatus } from '../format';

const COLUMNS: Column<Action>[] = [
  { key: 'time', title: 'Time', render: (row) => new Date(row.requestedAt).toLocaleString() },
  { key: 'app', title: 'Application', render: (row) => row.applicationName },
  { key: 'title', title: 'Item', className: 'wrap', render: (row) => row.title },
  { key: 'kind', title: 'Action', render: (row) =>
        ({ search: 'Search', grab: 'Grab', import: 'Import', add: 'Add', remove: 'Remove', list: 'List', unblock: 'Unblock' })[row.kind] +
        (row.automatic ? ' (Automatic)' : '') },
  {
    key: 'status',
    title: 'Result',
    render: (row) => (
      <Label tone={actionStatus(row).tone}>{actionStatus(row).text}</Label>
    ),
  },
  {
    key: 'message',
    title: 'Message',
    className: 'wrap',
    render: (row) => (
      <>
        {row.releaseTitle && <div className="release-title">{row.releaseTitle}</div>}
        {row.message}
      </>
    ),
  },
];

export function History() {
  const { data, error } = useHistory();
  return (
    <PageContent title="History">
      {error && <Alert tone="danger">{error.message}</Alert>}
      {!data && !error && <Loading />}
      {data?.length === 0 && <Alert tone="info">What you search for, grab, import, add and remove will be listed here</Alert>}
      {!!data?.length && <Table caption="History" columns={COLUMNS} rows={data} />}
    </PageContent>
  );
}
