import { FontAwesomeIcon } from '@fortawesome/react-fontawesome';
import { faPlus } from '@fortawesome/free-solid-svg-icons';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useState } from 'react';
import {
  type Service,
  type Stream,
  type StreamOptions,
  request,
  useApplications,
  useServices,
  useStatus,
  useStreamOptions,
  useStreams,
} from '../api';
import { Alert, Label, Loading, PageContent } from '../Components/ui';
import { formatRelative } from '../format';
import { CookiesFiles } from './CookiesFiles';
import { ImportConfig } from './ImportConfig';
import { ServiceEditor, StreamEditor } from './StreamEditors';

export function Streams() {
  const { data, error } = useStreams();
  const { data: services } = useServices();
  const { data: options } = useStreamOptions();
  const { data: status } = useStatus();
  const { data: applications } = useApplications();
  const [editing, setEditing] = useState<Stream | 'new' | null>(null);
  const [sharing, setSharing] = useState<Service | 'new' | null>(null);
  const [moving, setMoving] = useState(false);
  const locked = status?.demo ?? true;
  const allowed = applications?.some((app) => app.allowImport);
  // Streams that can't do anything, because their application doesn't take videos.
  const idle = applications?.filter(
    (app) => !app.allowImport && data?.some((row) => row.enabled && row.applicationId === app.id)
  );
  return (
    <PageContent title="Streams">
      <h2 className="section-title">Streams</h2>
      <p className="muted">
        Where the episodes of a series can be found online, such as a YouTube channel or playlist.
        Pick a video in Interactive Search, or set a stream to automatic and Harvestarr downloads
        what is missing after each scan. A series can have several; they are tried in the order you
        added them. A stream can also be for all movies that Radarr is missing, and then you always
        pick. Only add videos you are allowed to download.
      </p>
      {status && !status.stagingDirectory && (
        <Alert tone="warning">
          Downloads are off. Set a staging folder under Settings &gt; General.
        </Alert>
      )}
      {applications && !allowed && (
        <Alert tone="warning">
          Turn on Allow Imports for Sonarr or Radarr under Settings &gt; Applications.
        </Alert>
      )}
      {allowed && !!idle?.length && (
        <Alert tone="warning">
          Streams for {idle.map((app) => app.name).join(', ')} do nothing until you turn on Allow
          Imports for it under Settings &gt; Applications.
        </Alert>
      )}
      {!!status?.importSeries.length && (
        <Alert tone="info">
          HARVESTARR_IMPORT_SERIES limits downloads to: {status.importSeries.join(', ')}. That rules
          out movies
        </Alert>
      )}
      {error && <Alert tone="danger">{error.message}</Alert>}
      {!data && !error && <Loading />}
      <div className="cards">
        {data?.map((stream) => (
          <button
            key={stream.id}
            type="button"
            className="card"
            disabled={locked}
            onClick={() => setEditing(stream)}
          >
            <strong>{stream.seriesTitle}</strong>
            <span className="muted">{stream.fullUrl}</span>
            <span>
              {!stream.enabled && <Label>Disabled</Label>}
              {stream.automatic && <Label tone="info">Automatic</Label>}
              <Label>{stream.applicationName}</Label>
            </span>
            {stream.automatic && stream.checkedAt && (
              <small className="muted">Checked {formatRelative(stream.checkedAt)}</small>
            )}
            {stream.lastError && <small className="text-danger">{stream.lastError}</small>}
          </button>
        ))}
        {!locked && <AddCard label="Add stream" onClick={() => setEditing('new')} />}
      </div>

      <h2 className="section-title">Shared Settings</h2>
      <p className="muted">
        For streams that need the same login, cookies or rules. Each stream chooses what to take.
      </p>
      <div className="cards">
        {services?.map((service) => (
          <button
            key={service.id}
            type="button"
            className="card"
            disabled={locked}
            onClick={() => setSharing(service)}
          >
            <strong>{service.title}</strong>
            <span className="muted">{service.url}</span>
          </button>
        ))}
        {!locked && <AddCard label="Add shared settings" onClick={() => setSharing('new')} />}
      </div>

      <CookiesFiles locked={locked} />

      <h2 className="section-title">Move From Stream Harvestarr</h2>
      <p className="muted">
        Takes over the settings in its config.yml: Sonarr, streams, shared settings and options. You
        see what would change before anything does.
      </p>
      <button type="button" className="button" disabled={locked} onClick={() => setMoving(true)}>
        Import config.yml
      </button>

      <h2 className="section-title">Options</h2>
      {options && <Options key={JSON.stringify(options)} saved={options} locked={locked} />}
      {editing && (
        <StreamEditor
          stream={editing === 'new' ? null : editing}
          onClose={() => setEditing(null)}
        />
      )}
      {moving && <ImportConfig onClose={() => setMoving(false)} />}
      {sharing && (
        <ServiceEditor
          service={sharing === 'new' ? null : sharing}
          onClose={() => setSharing(null)}
        />
      )}
    </PageContent>
  );
}

function AddCard({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button type="button" className="card card-add" aria-label={label} onClick={onClick}>
      <FontAwesomeIcon icon={faPlus} size="2x" />
    </button>
  );
}

function Options({ saved, locked }: { saved: StreamOptions; locked: boolean }) {
  const client = useQueryClient();
  const [form, setForm] = useState(saved);
  const save = useMutation({
    mutationFn: () => request('PUT', 'stream/options', form),
    onSuccess: () => client.invalidateQueries({ queryKey: ['streams', 'options'] }),
  });
  const set = (changes: Partial<StreamOptions>) => setForm({ ...form, ...changes });
  const changed = JSON.stringify(form) !== JSON.stringify(saved);
  const seconds = (
    key: 'sleepRequests' | 'downloadDelay' | 'rateLimitSleep' | 'backoffMax',
    label: string,
    help: string
  ) => (
    <label className="field">
      <span>{label}</span>
      <input
        type="number"
        min={0}
        required
        value={form[key]}
        onChange={(event) => set({ [key]: Math.floor(+event.target.value) })}
      />
      <small>{help}</small>
    </label>
  );
  return (
    <form
      onSubmit={(event: FormEvent) => {
        event.preventDefault();
        save.mutate();
      }}
    >
      <fieldset disabled={locked} className="plain">
        <label className="field">
          <span>Default Format</span>
          <input
            required
            value={form.defaultFormat}
            onChange={(event) => set({ defaultFormat: event.target.value })}
          />
          <small>A yt-dlp format selection</small>
        </label>
        <label className="field">
          <span>Container</span>
          <select
            value={form.container}
            onChange={(event) => set({ container: event.target.value })}
          >
            {['mkv', 'mp4', 'webm', 'mov', 'avi', 'flv'].map((name) => (
              <option key={name}>{name}</option>
            ))}
          </select>
          <small>Used when picture and sound come separately</small>
        </label>
        {seconds('sleepRequests', 'Seconds Between Requests', '1 to 3 helps to avoid limits')}
        {seconds(
          'downloadDelay',
          'Extra Seconds Between Downloads',
          'On top of the 5 to 30 seconds that Harvestarr always waits'
        )}
        {seconds(
          'rateLimitSleep',
          'Seconds to Pause When Limited',
          'When a site says to slow down, nothing is requested for this long'
        )}
        <label className="check">
          <input
            type="checkbox"
            checked={form.exponentialBackoff}
            onChange={(event) => set({ exponentialBackoff: event.target.checked })}
          />
          Pause longer each time in a row
        </label>
        {form.exponentialBackoff && (
          <label className="field">
            <span>Multiply the Pause By</span>
            <input
              type="number"
              min={0.1}
              max={100}
              step={0.1}
              required
              value={form.backoffMultiplier}
              onChange={(event) => set({ backoffMultiplier: +event.target.value })}
            />
          </label>
        )}
        {seconds('backoffMax', 'Longest Pause in Seconds', 'No pause is longer than this')}
        {save.error && <Alert tone="danger">{save.error.message}</Alert>}
        <button type="submit" className="button button-primary" disabled={save.isPending || !changed}>
          Save Options
        </button>
      </fieldset>
    </form>
  );
}
