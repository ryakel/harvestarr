import { faTrash, faXmark } from '@fortawesome/free-solid-svg-icons';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { type Download, isActive, request, useDownloads } from '../api';
import { type Column, Table } from '../Components/Table';
import { Alert, IconButton, Label, Loading, PageContent } from '../Components/ui';
import { downloadStatus, formatRelative } from '../format';

export function Queue() {
  const client = useQueryClient();
  const { data, error } = useDownloads();
  const change = useMutation({
    mutationFn: (row: Download) =>
      isActive(row)
        ? request('POST', `download/${row.id}/cancel`)
        : request('DELETE', `download/${row.id}`),
    onSettled: () => client.invalidateQueries({ queryKey: ['downloads'] }),
  });
  const columns: Column<Download>[] = [
    { key: 'title', title: 'Item', className: 'wrap release-title', render: (row) => row.title },
    {
      key: 'video',
      title: 'Video',
      className: 'wrap release-title',
      render: (row) => (
        <>
          <a href={row.url} target="_blank" rel="noreferrer">
            {row.videoTitle}
          </a>
          {row.message && <div className="muted">{row.message}</div>}
          {row.kept && (
            <div className="muted">
              Harvestarr won't try again by itself until you remove this. Removing it also deletes
              the kept video.
            </div>
          )}
        </>
      ),
    },
    {
      key: 'status',
      title: 'Status',
      render: (row) => (
        <Label tone={downloadStatus(row).tone}>
          {downloadStatus(row).text}
          {row.progress !== null && ` ${Math.floor(row.progress * 100)}%`}
        </Label>
      ),
    },
    { key: 'by', title: 'Started', render: (row) => (row.automatic ? 'Automatic' : 'By You') },
    { key: 'added', title: 'Added', render: (row) => formatRelative(row.createdAt) },
    {
      key: 'actions',
      title: 'Actions',
      bare: true,
      render: (row) =>
        row.status !== 'importing' && (
          <IconButton
            icon={isActive(row) ? faXmark : faTrash}
            label={
              isActive(row) ? `Cancel ${row.title}` : `Remove ${row.title} and any kept video`
            }
            disabled={change.isPending}
            onClick={() => change.mutate(row)}
          />
        ),
    },
  ];
  return (
    <PageContent title="Queue">
      {error && <Alert tone="danger">{error.message}</Alert>}
      {change.error && <Alert tone="danger">{change.error.message}</Alert>}
      {!data && !error && <Loading />}
      {data?.length === 0 && (
        <Alert tone="info">Videos you pick in Interactive Search, and those of automatic streams, will be listed
          here</Alert>
      )}
      {!!data?.length && <Table caption="Queue" columns={columns} rows={data} />}
    </PageContent>
  );
}
