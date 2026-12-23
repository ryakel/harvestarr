import { FontAwesomeIcon } from '@fortawesome/react-fontawesome';
import { faPlus } from '@fortawesome/free-solid-svg-icons';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useState } from 'react';
import {
  type Preference,
  type Source,
  type StreamOptions,
  request,
  useSources,
  useStatus,
  useStreamOptions,
} from '../api';
import { Alert, Label, Loading, Modal, PageContent } from '../Components/ui';

export function Sources() {
  const { data, error } = useSources();
  const { data: status } = useStatus();
  const { data: options } = useStreamOptions();
  const [editing, setEditing] = useState<Source | 'new' | null>(null);
  const locked = status?.demo ?? true;
  return (
    <PageContent title="Sources">
      <h2 className="section-title">Sources</h2>
      <p className="muted">
        Where Interactive Search looks. What you pick goes to Sonarr or Radarr, which downloads it
        with its own download client, so allow searches for them too.
      </p>
      {error && <Alert tone="danger">{error.message}</Alert>}
      {!data && !error && <Loading />}
      <div className="cards">
        {data?.map((source) => (
          <button
            key={source.id}
            type="button"
            className="card"
            disabled={locked}
            onClick={() => setEditing(source)}
          >
            <strong>{source.name}</strong>
            <span className="muted">{source.baseUrl}</span>
            <span>{!source.enabled && <Label>Disabled</Label>}</span>
          </button>
        ))}
        {!locked && (
          <button
            type="button"
            className="card card-add"
            aria-label="Add source"
            onClick={() => setEditing('new')}
          >
            <FontAwesomeIcon icon={faPlus} size="2x" />
          </button>
        )}
      </div>
      <h2 className="section-title">Which Goes First</h2>
      <p className="muted">
        For an episode or movie that both an indexer and a stream could have. Interactive Search lists the
        first choice on top, and you can still pick either. Automatic streams follow the order by
        themselves. Between Usenet and torrents, the delay
        profiles in Sonarr and Radarr decide.
      </p>
      <p className="muted">
        For movies this is only the order in Interactive Search, because movies are never downloaded
        from a stream without a click.
      </p>
      {options && <Precedence key={JSON.stringify(options)} saved={options} locked={locked} />}
      {editing && (
        <Editor source={editing === 'new' ? null : editing} onClose={() => setEditing(null)} />
      )}
    </PageContent>
  );
}

function Precedence({ saved, locked }: { saved: StreamOptions; locked: boolean }) {
  const client = useQueryClient();
  const [form, setForm] = useState(saved);
  const save = useMutation({
    mutationFn: () => request('PUT', 'stream/options', form),
    onSuccess: () => client.invalidateQueries({ queryKey: ['streams', 'options'] }),
  });
  const set = (changes: Partial<StreamOptions>) => setForm({ ...form, ...changes });
  const changed = JSON.stringify(form) !== JSON.stringify(saved);
  return (
    <form
      onSubmit={(event: FormEvent) => {
        event.preventDefault();
        save.mutate();
      }}
    >
      <fieldset disabled={locked} className="plain">
        <label className="field">
          <span>First Choice</span>
          <select
            value={form.prefer}
            onChange={(event) => set({ prefer: event.target.value as Preference })}
          >
            <option value="streams">Streams, such as YouTube</option>
            <option value="indexers">Indexers, through Sonarr or Radarr</option>
          </select>
          <small>A stream can differ from this. See its settings</small>
        </label>
        {form.prefer === 'indexers' && (
          <label className="field">
            <span>Hours for Sonarr</span>
            <input
              type="number"
              min={1}
              max={8760}
              required
              value={form.headStartHours}
              onChange={(event) => set({ headStartHours: Math.floor(+event.target.value) })}
            />
            <small>How long a new episode is left to Sonarr before a stream is used</small>
          </label>
        )}
        <label className="check">
          <input
            type="checkbox"
            checked={form.autoSearch}
            onChange={(event) => set({ autoSearch: event.target.checked })}
          />
          Ask Sonarr to search without a click
        </label>
        <p className="muted">
          Only for series with an automatic stream, when it is the indexers&apos; turn. Sonarr then
          picks the release and downloads it with its own client. At most 5 episodes after each
          scan, and each once a month. Needs Allow Searches.
        </p>
        {save.error && <Alert tone="danger">{save.error.message}</Alert>}
        <button
          type="submit"
          className="button button-primary"
          disabled={save.isPending || !changed}
        >
          Save Order
        </button>
      </fieldset>
    </form>
  );
}

function Editor({ source, onClose }: { source: Source | null; onClose: () => void }) {
  const client = useQueryClient();
  const [name, setName] = useState(source?.name ?? 'Prowlarr');
  const [baseUrl, setBaseUrl] = useState(source?.baseUrl ?? '');
  const [apiKey, setApiKey] = useState('');
  const [enabled, setEnabled] = useState(source?.enabled ?? true);
  const body = { kind: 'prowlarr', name, baseUrl, enabled, apiKey: apiKey || undefined };
  const done = async () => {
    await client.invalidateQueries({ queryKey: ['sources'] });
    onClose();
  };
  const test = useMutation({
    mutationFn: () =>
      request<{ version: string }>('POST', 'source/test', { ...body, id: source?.id }),
  });
  const save = useMutation({
    mutationFn: () =>
      source ? request('PUT', `source/${source.id}`, body) : request('POST', 'source', body),
    onSuccess: done,
  });
  const remove = useMutation({
    mutationFn: () => request('DELETE', `source/${source!.id}`),
    onSuccess: done,
  });
  const problem = save.error ?? test.error ?? remove.error;
  return (
    <Modal
      title={source ? `Edit ${source.name}` : 'Add Prowlarr'}
      onClose={onClose}
      footer={
        <>
          {source && (
            <button
              type="button"
              className="button button-danger push-left"
              onClick={() => remove.mutate()}
              disabled={remove.isPending}
            >
              Delete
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
            form="source"
            className="button button-primary"
            disabled={save.isPending}
          >
            Save
          </button>
        </>
      }
    >
      <form
        id="source"
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        <label className="field">
          <span>Name</span>
          <input required value={name} onChange={(event) => setName(event.target.value)} />
        </label>
        <label className="field">
          <span>URL</span>
          <input
            required
            type="url"
            placeholder="http://prowlarr:9696"
            value={baseUrl}
            onChange={(event) => setBaseUrl(event.target.value)}
          />
          <small>Sonarr and Radarr must be able to reach Prowlarr at this same address</small>
        </label>
        <label className="field">
          <span>API Key</span>
          <input
            type="password"
            autoComplete="off"
            required={!source}
            placeholder={source ? 'Unchanged' : ''}
            value={apiKey}
            onChange={(event) => setApiKey(event.target.value)}
          />
          <small>In Prowlarr, see Settings &gt; General</small>
        </label>
        <label className="check">
          <input
            type="checkbox"
            checked={enabled}
            onChange={(event) => setEnabled(event.target.checked)}
          />
          Enabled
        </label>
      </form>
      {test.data && <Alert tone="success">Connected to version {test.data.version}</Alert>}
      {problem && <Alert tone="danger">{problem.message}</Alert>}
    </Modal>
  );
}
