import { type Action, useHistory } from '../api';
import { type Column, Table } from '../Components/Table';
import { Alert, Label, Loading, PageContent } from '../Components/ui';
import { ACTION_STATUS } from '../format';

const COLUMNS: Column<Action>[] = [
  { key: 'time', title: 'Time', render: (row) => new Date(row.requestedAt).toLocaleString() },
  { key: 'app', title: 'Application', render: (row) => row.applicationName },
  { key: 'title', title: 'Searched For', render: (row) => row.title },
  {
    key: 'status',
    title: 'Result',
    render: (row) => (
      <Label tone={ACTION_STATUS[row.status].tone}>{ACTION_STATUS[row.status].text}</Label>
    ),
  },
  { key: 'message', title: 'Message', className: 'wrap', render: (row) => row.message },
];

export function History() {
  const { data, error } = useHistory();
  return (
    <PageContent title="History">
      {error && <Alert tone="danger">{error.message}</Alert>}
      {!data && !error && <Loading />}
      {data?.length === 0 && <Alert tone="info">Searches you start will be listed here</Alert>}
      {!!data?.length && <Table caption="History" columns={COLUMNS} rows={data} />}
    </PageContent>
  );
}
