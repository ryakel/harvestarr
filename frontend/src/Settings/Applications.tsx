import { FontAwesomeIcon } from '@fortawesome/react-fontawesome';
import { faPlus } from '@fortawesome/free-solid-svg-icons';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useState } from 'react';
import { type Application, type ApplicationInput, request, useApplications, useStatus } from '../api';
import { Alert, Label, Loading, Modal, PageContent } from '../Components/ui';
import { formatRelative } from '../format';
import { SeerrSettings } from './SeerrSettings';

const EXAMPLE = { sonarr: 'http://sonarr:8989', radarr: 'http://radarr:7878' };

export function Applications() {
  const { data, error } = useApplications();
  const { data: status } = useStatus();
  const [editing, setEditing] = useState<Application | 'new' | null>(null);
  const locked = status?.demo ?? true;
  return (
    <PageContent title="Applications">
      <h2 className="section-title">Applications</h2>
      <p className="muted">Harvestarr only reads from these, unless you allow more for one.</p>
      {status?.demo && (
        <Alert tone="info">Demo mode uses two built-in synthetic applications, which can't be changed.</Alert>
      )}
      {error && <Alert tone="danger">{error.message}</Alert>}
      {!data && !error && <Loading />}
      <div className="cards">
        {data?.map((app) => (
          <button
            key={app.id}
            type="button"
            className="card"
            disabled={locked}
            onClick={() => setEditing(app)}
          >
            <strong>{app.name}</strong>
            <span className="muted">{app.baseUrl}</span>
            <span>
              {!app.enabled && <Label>Disabled</Label>}
              {app.enabled && app.lastError && <Label tone="danger">Unavailable</Label>}
              {app.enabled && !app.lastError && app.lastSuccessAt && <Label tone="success">Connected</Label>}
              {app.allowSearch && <Label tone="info">Searches Allowed</Label>}
              {app.allowImport && <Label tone="info">Imports Allowed</Label>}
              {app.allowManage && <Label tone="info">Changes Allowed</Label>}
              {app.version && <Label>{app.version}</Label>}
            </span>
            <span className="muted">Last read {formatRelative(app.lastSuccessAt)}</span>
          </button>
        ))}
        {!locked && (
          <button
            type="button"
            className="card card-add"
            aria-label="Add application"
            onClick={() => setEditing('new')}
          >
            <FontAwesomeIcon icon={faPlus} size="2x" />
          </button>
        )}
      </div>
      <SeerrSettings locked={locked} />
      {editing && (
        <Editor application={editing === 'new' ? null : editing} onClose={() => setEditing(null)} />
      )}
    </PageContent>
  );
}

function Editor({ application, onClose }: { application: Application | null; onClose: () => void }) {
  const client = useQueryClient();
  const [form, setForm] = useState<ApplicationInput>(
    application
      ? {
          kind: application.kind,
          name: application.name,
          baseUrl: application.baseUrl,
          externalUrl: application.externalUrl,
          enabled: application.enabled,
          allowSearch: application.allowSearch,
          allowImport: application.allowImport,
          allowManage: application.allowManage,
          importPath: application.importPath,
          decides: application.decides,
        }
      : {
          kind: 'sonarr',
          name: 'Sonarr',
          baseUrl: '',
          externalUrl: null,
          enabled: true,
          allowSearch: false,
          allowImport: false,
          allowManage: false,
          importPath: null,
          decides: false,
        }
  );
  const { data: status } = useStatus();
  const [confirming, setConfirming] = useState(false);
  const done = async () => {
    await client.invalidateQueries();
    onClose();
  };
  const test = useMutation({
    mutationFn: () =>
      request<{ version: string }>('POST', 'application/test', { ...form, id: application?.id }),
  });
  const save = useMutation({
    mutationFn: () =>
      application
        ? request('PUT', `application/${application.id}`, form)
        : request('POST', 'application', form),
    onSuccess: done,
  });
  const remove = useMutation({
    mutationFn: () => request('DELETE', `application/${application!.id}`),
    onSuccess: done,
  });
  const set = (changes: Partial<ApplicationInput>) => {
    test.reset();
    setForm({ ...form, ...changes });
  };
  const submit = (event: FormEvent) => {
    event.preventDefault();
    save.mutate();
  };
  const problem = save.error ?? test.error ?? remove.error;

  return (
    <Modal
      title={application ? `Edit ${application.name}` : 'Add Application'}
      onClose={onClose}
      footer={
        <>
          {application && (
            <button
              type="button"
              className="button button-danger push-left"
              onClick={() => (confirming ? remove.mutate() : setConfirming(true))}
              disabled={remove.isPending}
            >
              {confirming ? 'Delete with its findings and exclusions?' : 'Delete'}
            </button>
          )}
          <button
            type="button"
            className="button"
            onClick={() => test.mutate()}
            disabled={test.isPending || !form.baseUrl}
          >
            {test.isPending ? 'Testing…' : 'Test'}
          </button>
          <button type="button" className="button" onClick={onClose}>
            Cancel
          </button>
          <button
            type="submit"
            form="application"
            className="button button-primary"
            disabled={save.isPending}
          >
            Save
          </button>
        </>
      }
    >
      <form id="application" onSubmit={submit}>
        {!application && (
          <label className="field">
            <span>Type</span>
            <select
              value={form.kind}
              onChange={(event) => {
                const kind = event.target.value as 'sonarr' | 'radarr';
                const untouched = form.name === 'Sonarr' || form.name === 'Radarr';
                set({ kind, allowImport: false, decides: false, name: untouched ? (kind === 'sonarr' ? 'Sonarr' : 'Radarr') : form.name });
              }}
            >
              <option value="sonarr">Sonarr</option>
              <option value="radarr">Radarr</option>
            </select>
          </label>
        )}
        <label className="field">
          <span>Name</span>
          <input required value={form.name} onChange={(event) => set({ name: event.target.value })} />
        </label>
        <label className="field">
          <span>URL</span>
          <input
            required
            type="url"
            placeholder={EXAMPLE[form.kind]}
            value={form.baseUrl}
            onChange={(event) => set({ baseUrl: event.target.value })}
          />
          <small>Include the port and any URL base, such as http://server:8989/sonarr</small>
        </label>
        <label className="field">
          <span>External URL</span>
          <input
            type="url"
            placeholder={form.baseUrl}
            value={form.externalUrl ?? ''}
            onChange={(event) => set({ externalUrl: event.target.value || null })}
          />
          <small>For links, if your browser needs another address than Harvestarr does</small>
        </label>
        <label className="field">
          <span>API Key</span>
          <input
            type="password"
            autoComplete="off"
            required={!application}
            placeholder={application ? 'Unchanged' : ''}
            value={form.apiKey ?? ''}
            onChange={(event) => set({ apiKey: event.target.value || undefined })}
          />
          <small>In {form.kind === 'sonarr' ? 'Sonarr' : 'Radarr'}, see Settings &gt; General</small>
        </label>
        <label className="check">
          <input
            type="checkbox"
            checked={form.enabled}
            onChange={(event) => set({ enabled: event.target.checked })}
          />
          Enabled
        </label>
        <label className="check">
          <input
            type="checkbox"
            checked={form.allowSearch}
            onChange={(event) => set({ allowSearch: event.target.checked })}
          />
          Allow Searches
        </label>
        <small className="muted">
          Adds a search button to missing items. {form.kind === 'sonarr' ? 'Sonarr' : 'Radarr'} then
          downloads what it finds, or a release you pick, by its own rules. Harvestarr only
          does this by itself if you turn that on under Settings &gt; Sources.
        </small>
        <label className="check">
          <input
            type="checkbox"
            checked={form.allowManage}
            onChange={(event) => set({ allowManage: event.target.checked })}
          />
          Allow Adding and Removing
        </label>
        <small className="muted">
          Lets you add {form.kind === 'sonarr' ? 'series' : 'movies'} to{' '}
          {form.kind === 'sonarr' ? 'Sonarr' : 'Radarr'} from here, remove them, and turn its lists
          on or off. Only when you click, and your files are never deleted.
        </small>
        <label className="check">
          <input
            type="checkbox"
            checked={form.allowImport}
            onChange={(event) =>
              set({ allowImport: event.target.checked, decides: form.decides && event.target.checked })
            }
          />
          Allow Imports
        </label>
        <small className="muted">
          Lets you download a missing {form.kind === 'sonarr' ? 'episode' : 'movie'} from a stream.
          Harvestarr checks the video and {form.kind === 'sonarr' ? 'Sonarr' : 'Radarr'} copies it
          into the library. A file you already have is never replaced.
        </small>
        {form.allowImport && !status?.stagingDirectory && (
          <Alert tone="warning">
            Downloads also need a staging folder. Set it under Settings &gt; General.
          </Alert>
        )}
        {form.allowImport && (
          <label className="field">
            <span>Staging Folder in {form.kind === 'sonarr' ? 'Sonarr' : 'Radarr'}</span>
            <input
              placeholder={status?.stagingDirectory ?? '/staging'}
              value={form.importPath ?? ''}
              onChange={(event) => set({ importPath: event.target.value || null })}
            />
            <small>
              Only if {form.kind === 'sonarr' ? 'Sonarr' : 'Radarr'} sees the same folder at another
              path
            </small>
          </label>
        )}
        {form.allowImport && form.kind === 'sonarr' && (
          <>
            <label className="check">
              <input
                type="checkbox"
                checked={form.decides}
                onChange={(event) => set({ decides: event.target.checked })}
              />
              Let Sonarr Choose
            </label>
            <small className="muted">
              For automatic streams. Instead of downloading by itself, Harvestarr offers what it
              finds to Sonarr like an indexer does, and Sonarr decides by its own rules.
            </small>
          </>
        )}
        {form.decides && !application?.decides && (
          <Alert tone="info">Save, then open this again to see what to enter in Sonarr.</Alert>
        )}
        {form.decides && application?.decides && <Connection application={application} />}
      </form>
      {test.data && <Alert tone="success">Connected to version {test.data.version}</Alert>}
      {problem && <Alert tone="danger">{problem.message}</Alert>}
    </Modal>
  );
}

function Connection({ application }: { application: Application }) {
  const { data, error } = useQuery({
    queryKey: ['connection', application.id],
    queryFn: () =>
      request<{ key: string; urlBase: string }>('GET', `application/${application.id}/connection`),
    gcTime: 0,
  });
  if (error) {
    return <Alert tone="danger">{error.message}</Alert>;
  }
  if (!data) {
    return <Loading />;
  }
  return (
    <section aria-label="What to enter in Sonarr">
      <p>
        <strong>Then in Sonarr</strong>, with <code>harvestarr</code> and <code>8790</code> as the
        host and port where Sonarr reaches Harvestarr:
      </p>
      <ol>
        <li>
          Settings &gt; Download Clients: add <strong>SABnzbd</strong>. Under Advanced, set URL Base
          to <code>{`${data.urlBase}/sabnzbd`}</code> and Client Priority to 50. Keep the category{' '}
          <code>tv</code>.
        </li>
        <li>
          Settings &gt; Indexers: add <strong>Newznab</strong> (Custom) with the URL{' '}
          <code>{`http://harvestarr:8790${data.urlBase}/newznab`}</code>. Under Advanced, set Download
          Client to the one you just added.
        </li>
      </ol>
      <label className="field">
        <span>API Key for Both</span>
        <input readOnly value={data.key} onFocus={(event) => event.target.select()} />
        <small>
          Only for this. Turn Let Sonarr Choose off and on again for a new one
        </small>
      </label>
      <Alert tone="warning">
        Sonarr has to move the video, so it needs to be able to write to the staging folder.
      </Alert>
    </section>
  );
}
