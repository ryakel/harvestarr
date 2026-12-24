import { FontAwesomeIcon } from '@fortawesome/react-fontawesome';
import { faPlus } from '@fortawesome/free-solid-svg-icons';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useState } from 'react';
import { type SeerrConnection, request, useSeerr } from '../api';
import { Alert, Label, Loading, Modal } from '../Components/ui';

export function SeerrSettings({ locked }: { locked: boolean }) {
  const { data, error } = useSeerr();
  const [editing, setEditing] = useState(false);
  return (
    <>
      <h2 className="section-title">Requests</h2>
      <p className="muted">
        Connect Seerr to see who asked for a missing item, and which requests never arrived.
        Harvestarr only reads from it. Seerr was formerly known as Overseerr and Jellyseerr, and
        those still work here.
      </p>
      {error && <Alert tone="danger">{error.message}</Alert>}
      {data === undefined && !error && <Loading />}
      <div className="cards">
        {data && (
          <button
            type="button"
            className="card"
            disabled={locked}
            onClick={() => setEditing(true)}
          >
            <strong>Seerr</strong>
            <span className="muted">{data.baseUrl}</span>
            <span>
              {data.lastError && <Label tone="danger">Unavailable</Label>}
              {!data.lastError && data.lastSuccessAt && <Label tone="success">Connected</Label>}
            </span>
          </button>
        )}
        {data === null && !locked && (
          <button
            type="button"
            className="card card-add"
            aria-label="Connect Seerr"
            onClick={() => setEditing(true)}
          >
            <FontAwesomeIcon icon={faPlus} size="2x" />
          </button>
        )}
      </div>
      {editing && <Editor saved={data ?? null} onClose={() => setEditing(false)} />}
    </>
  );
}

function Editor({ saved, onClose }: { saved: SeerrConnection | null; onClose: () => void }) {
  const client = useQueryClient();
  const [baseUrl, setBaseUrl] = useState(saved?.baseUrl ?? '');
  const [externalUrl, setExternalUrl] = useState(saved?.externalUrl ?? '');
  const [apiKey, setApiKey] = useState('');
  const body = { baseUrl, externalUrl: externalUrl || null, apiKey: apiKey || undefined };
  const done = async () => {
    await client.invalidateQueries({ queryKey: ['seerr'] });
    await client.invalidateQueries({ queryKey: ['wanted'] });
    onClose();
  };
  const test = useMutation({
    mutationFn: () => request<{ version: string }>('POST', 'seerr/test', body),
  });
  const save = useMutation({ mutationFn: () => request('PUT', 'seerr', body), onSuccess: done });
  const remove = useMutation({ mutationFn: () => request('DELETE', 'seerr'), onSuccess: done });
  const problem = save.error ?? test.error ?? remove.error;
  return (
    <Modal
      title={saved ? 'Edit Seerr' : 'Connect Seerr (formerly Overseerr)'}
      onClose={onClose}
      footer={
        <>
          {saved && (
            <button
              type="button"
              className="button button-danger push-left"
              onClick={() => remove.mutate()}
              disabled={remove.isPending}
            >
              Disconnect
            </button>
          )}
          <button
            type="button"
            className="button"
            onClick={() => test.mutate()}
            disabled={test.isPending || !baseUrl}
          >
            {test.isPending ? 'Testing…' : 'Test'}
          </button>
          <button type="button" className="button" onClick={onClose}>
            Cancel
          </button>
          <button
            type="submit"
            form="seerr"
            className="button button-primary"
            disabled={save.isPending}
          >
            Save
          </button>
        </>
      }
    >
      <form
        id="seerr"
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        <label className="field">
          <span>URL</span>
          <input
            required
            type="url"
            placeholder="http://seerr:5055"
            value={baseUrl}
            onChange={(event) => setBaseUrl(event.target.value)}
          />
        </label>
        <label className="field">
          <span>External URL</span>
          <input
            type="url"
            placeholder={baseUrl}
            value={externalUrl}
            onChange={(event) => setExternalUrl(event.target.value)}
          />
          <small>For links, if your browser needs another address than Harvestarr does</small>
        </label>
        <label className="field">
          <span>API Key</span>
          <input
            type="password"
            autoComplete="off"
            required={!saved}
            placeholder={saved ? 'Unchanged' : ''}
            value={apiKey}
            onChange={(event) => setApiKey(event.target.value)}
          />
          <small>In Seerr, see Settings &gt; General</small>
        </label>
      </form>
      {test.data && <Alert tone="success">Connected to version {test.data.version}</Alert>}
      {problem && <Alert tone="danger">{problem.message}</Alert>}
    </Modal>
  );
}
