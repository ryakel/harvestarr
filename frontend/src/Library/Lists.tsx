import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { Link } from 'react-router';
import {
  type Action,
  type ApplicationLists,
  type Blocked,
  type ImportList,
  request,
  useLists,
} from '../api';
import { type Column, Table } from '../Components/Table';
import { Alert, Label, Loading, PageContent } from '../Components/ui';

const MOST = 100; // blocked items to show at once
// What an application does with things that are on none of its lists any more.
const CLEANS: Record<string, string> = {
  keepAndUnmonitor: 'stops monitoring titles that are no longer on any list.',
  keepAndTag: 'tags titles that are no longer on any list.',
  removeAndKeep: 'removes titles that are no longer on any list, and keeps their files.',
  removeAndDelete: 'removes titles that are no longer on any list, and deletes their files.',
};

export function Lists() {
  const { data, error } = useLists();
  return (
    <PageContent title="Lists">
      <p className="muted">
        Lists add movies and series to Radarr and Sonarr by themselves. Turning one off keeps what it
        already added.
      </p>
      {error && <Alert tone="danger">Error loading the lists: {error.message}</Alert>}
      {!data && !error && <Loading />}
      {data?.length === 0 && (
        <Alert tone="info">
          Connect Radarr or Sonarr under <Link to="/settings/applications">Applications</Link> first.
        </Alert>
      )}
      {data?.map((app) => <Section key={app.applicationId} app={app} />)}
    </PageContent>
  );
}

function Section({ app }: { app: ApplicationLists }) {
  const client = useQueryClient();
  const [search, setSearch] = useState('');
  const change = useMutation({
    mutationFn: ({ what, body }: { what: 'switch' | 'unblock'; body: object }) =>
      request<Action>('POST', `list/${app.applicationId}/${what}`, body),
    onSettled: () =>
      Promise.all(
        ['lists', 'history'].map((key) => client.invalidateQueries({ queryKey: [key] }))
      ),
  });
  const failed = change.data && change.data.status !== 'sent' ? change.data.message : null;
  const found = app.blocked.filter((row) =>
    row.name.toLowerCase().includes(search.trim().toLowerCase())
  );
  const lists: Column<ImportList>[] = [
    { key: 'name', title: 'List', className: 'wrap', render: (row) => row.name },
    { key: 'source', title: 'Source', render: (row) => row.source },
    { key: 'folder', title: 'Folder', render: (row) => row.folder },
    {
      key: 'status',
      title: 'Status',
      render: (row) =>
        !row.on ? (
          <Label>Off</Label>
        ) : row.onlySuggests ? (
          <Label tone="info">Only Suggests</Label>
        ) : (
          <Label tone="success">On</Label>
        ),
    },
    ...(app.canChange
      ? [
          {
            key: 'switch',
            title: '',
            render: (row) => (
              <button
                type="button"
                className="button"
                aria-label={`Turn ${row.on ? 'off' : 'on'} ${row.name}`}
                disabled={change.isPending}
                onClick={() =>
                  change.mutate({
                    what: 'switch',
                    body: { listId: row.id, name: row.name, on: !row.on },
                  })
                }
              >
                Turn {row.on ? 'Off' : 'On'}
              </button>
            ),
          } satisfies Column<ImportList>,
        ]
      : []),
  ];
  const blocked: Column<Blocked>[] = [
    {
      key: 'name',
      title: app.kind === 'radarr' ? 'Blocked Movie' : 'Blocked Series',
      className: 'wrap',
      render: (row) => row.name,
    },
    ...(app.canChange
      ? [
          {
            key: 'unblock',
            title: '',
            render: (row) => (
              <button
                type="button"
                className="button"
                aria-label={`Unblock ${row.name}`}
                disabled={change.isPending}
                onClick={() =>
                  change.mutate({
                    what: 'unblock',
                    body: { id: row.id, externalId: row.externalId },
                  })
                }
              >
                Unblock
              </button>
            ),
          } satisfies Column<Blocked>,
        ]
      : []),
  ];
  return (
    <section className="lists">
      <h2 className="section-title">{app.applicationName}</h2>
      {app.error && <Alert tone="danger">Its lists could not be read: {app.error}</Alert>}
      {change.error && <Alert tone="danger">{change.error.message}</Alert>}
      {failed && <Alert tone="warning">{failed}</Alert>}
      {!app.error && (
        <>
          {CLEANS[app.syncLevel] && (
            <Alert tone={app.syncLevel === 'removeAndDelete' ? 'danger' : 'warning'}>
              {app.applicationName} {CLEANS[app.syncLevel]} Change that with Clean Library Level in{' '}
              <a href={app.link} target="_blank" rel="noreferrer">
                its own settings
              </a>
              .
            </Alert>
          )}
          {!app.canChange && (
            <p className="muted">
              To make changes here, turn on Allow Adding and Removing for {app.applicationName}{' '}
              under <Link to="/settings/applications">Applications</Link>.
            </p>
          )}
          {app.lists.length > 0 ? (
            <Table
              caption={`Lists in ${app.applicationName}`}
              columns={lists}
              rows={app.lists}
            />
          ) : (
            <p>No lists.</p>
          )}
          <p>
            <a href={app.link} target="_blank" rel="noreferrer">
              Create or edit lists in {app.applicationName}
            </a>
          </p>
          <h3>Blocked</h3>
          <p className="muted">Lists never add these. You still can.</p>
          {app.blocked.length > 10 && (
            <div className="search-row">
              <input
                type="search"
                placeholder="Search blocked titles"
                aria-label={`Search blocked titles in ${app.applicationName}`}
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />
            </div>
          )}
          {found.length > 0 ? (
            <Table
              caption={`Blocked in ${app.applicationName}`}
              columns={blocked}
              rows={found.slice(0, MOST)}
            />
          ) : (
            <p>{app.blocked.length ? 'Nothing found.' : 'Nothing is blocked.'}</p>
          )}
          {found.length > MOST && (
            <p className="muted">
              Showing {MOST} of {found.length}. Search to find the rest.
            </p>
          )}
        </>
      )}
    </section>
  );
}
