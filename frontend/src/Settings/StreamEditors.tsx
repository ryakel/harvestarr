import { useMutation, useQueryClient } from '@tanstack/react-query';
import { type FormEvent, type ReactNode, useState } from 'react';
import {
  ALL_MOVIES,
  type Service,
  type Preference,
  type ServiceInput,
  type SettingsGroup,
  type Stream,
  type StreamInput,
  type StreamTest,
  request,
  useSeries,
  useServices,
} from '../api';
import { Alert, Modal } from '../Components/ui';
import { GROUPS, NEW_SETTINGS, StreamFields } from './StreamFields';

function useEditor(path: string, id: number | undefined, body: object, onClose: () => void) {
  const client = useQueryClient();
  const onSuccess = async () => {
    await client.invalidateQueries({ queryKey: ['streams'] });
    await client.invalidateQueries({ queryKey: ['wanted'] });
    await client.invalidateQueries({ queryKey: ['downloads'] });
    onClose();
  };
  const save = useMutation({
    mutationFn: () =>
      id === undefined ? request('POST', path, body) : request('PUT', `${path}/${id}`, body),
    onSuccess,
  });
  const remove = useMutation({ mutationFn: () => request('DELETE', `${path}/${id}`), onSuccess });
  return { save, remove };
}

function EditorModal({
  title,
  exists,
  editor: { save, remove },
  onClose,
  extra,
  children,
}: {
  title: string;
  exists: boolean;
  editor: ReturnType<typeof useEditor>;
  onClose: () => void;
  extra?: ReactNode;
  children: ReactNode;
}) {
  const problem = save.error ?? remove.error;
  return (
    <Modal
      title={title}
      onClose={onClose}
      footer={
        <>
          {exists && (
            <button
              type="button"
              className="button button-danger push-left"
              onClick={() => remove.mutate()}
              disabled={remove.isPending}
            >
              Delete
            </button>
          )}
          {extra}
          <button type="button" className="button" onClick={onClose}>
            Cancel
          </button>
          <button
            type="submit"
            form="editor"
            className="button button-primary"
            disabled={save.isPending}
          >
            Save
          </button>
        </>
      }
    >
      <form
        id="editor"
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        {children}
      </form>
      {problem && <Alert tone="danger">{problem.message}</Alert>}
    </Modal>
  );
}

export function ServiceEditor({
  service,
  onClose,
}: {
  service: Service | null;
  onClose: () => void;
}) {
  const [form, setForm] = useState<ServiceInput>(
    service ?? { ...NEW_SETTINGS, title: '', url: null }
  );
  const set = (changes: Partial<ServiceInput>) => setForm({ ...form, ...changes });
  const editor = useEditor('stream/service', service?.id, form, onClose);
  return (
    <EditorModal
      title={service ? `Edit ${service.title}` : 'Add Shared Settings'}
      exists={!!service}
      editor={editor}
      onClose={onClose}
    >
      <label className="field">
        <span>Name</span>
        <input
          required
          maxLength={100}
          value={form.title}
          onChange={(event) => set({ title: event.target.value })}
        />
      </label>
      <label className="field">
        <span>URL</span>
        <input
          type="url"
          placeholder="https://www.youtube.com/"
          value={form.url ?? ''}
          onChange={(event) => set({ url: event.target.value || null })}
        />
        <small>
          Streams can then give only the rest of their address. A login or cookies file here is
          never used for another site, so it needs this
        </small>
      </label>
      <StreamFields form={form} set={set} hasPassword={service?.hasPassword ?? false} />
    </EditorModal>
  );
}

const NEW_STREAM: StreamInput = {
  ...NEW_SETTINGS,
  applicationId: 0,
  seriesKey: '',
  serviceId: null,
  inherit: [],
  url: '',
  enabled: true,
  automatic: false,
  prefer: null,
};
const ALL_GROUPS = Object.keys(GROUPS) as SettingsGroup[];

export function StreamEditor({ stream, onClose }: { stream: Stream | null; onClose: () => void }) {
  const { data: series } = useSeries();
  const { data: services } = useServices();
  const [form, setForm] = useState<StreamInput>(stream ?? NEW_STREAM);
  const set = (changes: Partial<StreamInput>) => setForm({ ...form, ...changes });
  const editor = useEditor('stream', stream?.id, form, onClose);
  const test = useMutation({
    mutationFn: () => request<StreamTest>('POST', 'stream/test', { ...form, id: stream?.id }),
  });
  const service = services?.find((row) => row.id === form.serviceId);
  // Until the lists are here, don't let the browser object to what is already saved.
  const loading = form.serviceId !== null && !services;
  const movies = form.seriesKey === ALL_MOVIES;
  const relative = !!service?.url || loading;
  const unlisted =
    stream &&
    !series?.some((row) => row.applicationId === stream.applicationId && row.key === stream.seriesKey);
  return (
    <EditorModal
      title={stream ? `Edit ${stream.seriesTitle}` : 'Add Stream'}
      exists={!!stream}
      editor={editor}
      onClose={onClose}
      extra={
        <button
          type="button"
          className="button"
          onClick={() => test.mutate()}
          disabled={test.isPending || !(form.url || service?.url) || !form.seriesKey}
        >
          {test.isPending ? 'Testing…' : 'Test'}
        </button>
      }
    >
      <label className="field">
        <span>For</span>
        <select
          required
          value={form.seriesKey && `${form.applicationId}/${form.seriesKey}`}
          onChange={(event) => {
            const [applicationId, seriesKey] = event.target.value.split('/');
            const automatic = form.automatic && seriesKey !== ALL_MOVIES;
            set({ applicationId: Number(applicationId), seriesKey, automatic });
          }}
        >
          <option value="" disabled>
            Choose a series or all movies
          </option>
          {unlisted && (
            <option value={`${stream.applicationId}/${stream.seriesKey}`}>{stream.seriesTitle}</option>
          )}
          {series?.map((row) => (
            <option
              key={`${row.applicationId}/${row.key}`}
              value={`${row.applicationId}/${row.key}`}
            >
              {row.title} ({row.applicationName})
            </option>
          ))}
        </select>
      </label>
      {!!services?.length && (
        <label className="field">
          <span>Shared Settings</span>
          <select
            value={form.serviceId ?? ''}
            onChange={(event) =>
              set(
                event.target.value
                  ? { serviceId: Number(event.target.value), inherit: ALL_GROUPS }
                  : { serviceId: null, inherit: [] }
              )
            }
          >
            <option value="">None</option>
            {services.map((row) => (
              <option key={row.id} value={row.id}>
                {row.title}
              </option>
            ))}
          </select>
        </label>
      )}
      {service && (
        <fieldset className="field">
          <legend>Take From {service.title}</legend>
          {ALL_GROUPS.map((group) => (
            <label key={group} className="check">
              <input
                type="checkbox"
                checked={form.inherit.includes(group)}
                onChange={(event) =>
                  set({
                    inherit: ALL_GROUPS.filter((name) =>
                      name === group ? event.target.checked : form.inherit.includes(name)
                    ),
                  })
                }
              />
              {GROUPS[group]}
            </label>
          ))}
        </fieldset>
      )}
      <label className="field">
        <span>URL</span>
        <input
          required={!relative}
          type={relative ? 'text' : 'url'}
          placeholder={service?.url ? '@channel' : 'https://www.youtube.com/@channel'}
          value={form.url}
          onChange={(event) => set({ url: event.target.value })}
        />
        <small>
          A channel or a playlist
          {service?.url && `. It can be only the part after ${service.url}`}
        </small>
      </label>
      <label className="check">
        <input
          type="checkbox"
          checked={form.enabled}
          onChange={(event) => set({ enabled: event.target.checked })}
        />
        Enabled
      </label>
      {movies ? (
        <small className="muted">
          Interactive Search on a missing movie looks here. You always pick the video yourself. It
          must have the title, not another year, and about the length Radarr expects.
        </small>
      ) : (
        <>
          <label className="check">
            <input
              type="checkbox"
              checked={form.automatic}
              onChange={(event) => set({ automatic: event.target.checked })}
            />
            Automatic
          </label>
          <small className="muted">
            Downloads the first match for every monitored episode that is missing, after each scan
            and without asking. Test the rules first. A file you already have is never replaced.
          </small>
        </>
      )}
      <label className="field">
        <span>Goes First</span>
        <select
          value={form.prefer ?? ''}
          onChange={(event) => set({ prefer: (event.target.value || null) as Preference | null })}
        >
          <option value="">As set under Settings &gt; Sources</option>
          <option value="streams">This stream</option>
          <option value="indexers">Indexers, through {movies ? 'Radarr' : 'Sonarr'}</option>
        </select>
      </label>
      <StreamFields
        form={form}
        set={set}
        inherit={form.inherit}
        hasPassword={stream?.hasPassword ?? false}
        movies={movies}
      />
      {test.data && <TestResult result={test.data} noun={movies ? 'movies' : 'episodes'} />}
      {test.error && <Alert tone="danger">{test.error.message}</Alert>}
    </EditorModal>
  );
}

function TestResult({ result, noun }: { result: StreamTest; noun: string }) {
  const found = result.items.filter((item) => item.videos.length);
  return (
    <>
      <Alert tone={found.length ? 'success' : 'warning'}>
        {result.videos} videos. They match {found.length} of {result.items.length} missing{' '}
        {noun}.
      </Alert>
      {found.length === 0 && result.examples.length > 0 && (
        <p className="muted">Videos are called, for example: {result.examples.join(' · ')}</p>
      )}
      <dl className="evidence">
        {found.map((row) => (
          <div key={`${row.season}x${row.episode} ${row.title} ${row.year}`}>
            <dt>
              {row.episode === null
                ? `${row.title}${row.year ? ` (${row.year})` : ''}`
                : `${row.season}x${String(row.episode).padStart(2, '0')} ${row.title}`}
            </dt>
            <dd>
              {row.videos.map((title) => (
                <div key={title}>{title}</div>
              ))}
            </dd>
          </div>
        ))}
      </dl>
    </>
  );
}
