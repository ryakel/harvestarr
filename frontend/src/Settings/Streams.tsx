import { FontAwesomeIcon } from '@fortawesome/react-fontawesome';
import { faPlus } from '@fortawesome/free-solid-svg-icons';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useState } from 'react';
import {
  type Stream,
  type StreamInput,
  type StreamTest,
  request,
  useApplications,
  useSeries,
  useStatus,
  useStreams,
} from '../api';
import { Alert, Label, Loading, Modal, PageContent } from '../Components/ui';

export function Streams() {
  const { data, error } = useStreams();
  const { data: status } = useStatus();
  const { data: applications } = useApplications();
  const [editing, setEditing] = useState<Stream | 'new' | null>(null);
  const locked = status?.demo ?? true;
  const allowed = applications?.some((app) => app.allowImport);
  return (
    <PageContent title="Streams">
      <h2 className="section-title">Streams</h2>
      <p className="muted">
        Where the episodes of a series can be found online, such as a YouTube channel or playlist.
        Interactive Search then shows matching videos, and downloads the one you pick. Only add
        videos you are allowed to download.
      </p>
      {status && !status.stagingDirectory && (
        <Alert tone="warning">
          Downloads are off. Set HARVESTARR_STAGING_DIR to a folder that Sonarr can read too.
        </Alert>
      )}
      {applications && !allowed && (
        <Alert tone="warning">Turn on Allow Imports for Sonarr under Settings &gt; Applications.</Alert>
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
            <span className="muted">{stream.url}</span>
            <span>
              {!stream.enabled && <Label>Disabled</Label>}
              <Label>{stream.applicationName}</Label>
            </span>
          </button>
        ))}
        {!locked && (
          <button
            type="button"
            className="card card-add"
            aria-label="Add stream"
            onClick={() => setEditing('new')}
          >
            <FontAwesomeIcon icon={faPlus} size="2x" />
          </button>
        )}
      </div>
      {editing && (
        <Editor stream={editing === 'new' ? null : editing} onClose={() => setEditing(null)} />
      )}
    </PageContent>
  );
}

const NEW: StreamInput = {
  applicationId: 0,
  seriesKey: '',
  url: '',
  enabled: true,
  channelSearch: false,
  sonarrMatch: null,
  sonarrReplace: '',
  siteMatch: null,
  siteReplace: '',
  require: null,
  strictParts: false,
  format: null,
  subtitles: [],
  autoSubtitles: false,
  cookiesFile: null,
};

function Editor({ stream, onClose }: { stream: Stream | null; onClose: () => void }) {
  const client = useQueryClient();
  const { data: series } = useSeries();
  const [form, setForm] = useState<StreamInput>(stream ?? NEW);
  const [subtitles, setSubtitles] = useState(form.subtitles.join(', '));
  const body = {
    ...form,
    subtitles: subtitles
      .split(',')
      .map((code) => code.trim())
      .filter(Boolean),
  };
  const done = async () => {
    await client.invalidateQueries({ queryKey: ['streams'] });
    await client.invalidateQueries({ queryKey: ['wanted'] });
    onClose();
  };
  const test = useMutation({
    mutationFn: () => request<StreamTest>('POST', 'stream/test', body),
  });
  const save = useMutation({
    mutationFn: () =>
      stream ? request('PUT', `stream/${stream.id}`, body) : request('POST', 'stream', body),
    onSuccess: done,
  });
  const remove = useMutation({
    mutationFn: () => request('DELETE', `stream/${stream!.id}`),
    onSuccess: done,
  });
  const set = (changes: Partial<StreamInput>) => setForm({ ...form, ...changes });
  const text = (key: 'sonarrMatch' | 'siteMatch' | 'require' | 'format' | 'cookiesFile') => ({
    value: form[key] ?? '',
    onChange: (event: { target: { value: string } }) => set({ [key]: event.target.value || null }),
  });
  const problem = save.error ?? test.error ?? remove.error;
  return (
    <Modal
      title={stream ? `Edit ${stream.seriesTitle}` : 'Add Stream'}
      onClose={onClose}
      footer={
        <>
          {stream && (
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
            disabled={test.isPending || !form.url || !form.seriesKey}
          >
            {test.isPending ? 'Testing…' : 'Test'}
          </button>
          <button type="button" className="button" onClick={onClose}>
            Cancel
          </button>
          <button
            type="submit"
            form="stream"
            className="button button-primary"
            disabled={save.isPending}
          >
            Save
          </button>
        </>
      }
    >
      <form
        id="stream"
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          save.mutate();
        }}
      >
        <label className="field">
          <span>Series</span>
          <select
            required
            value={form.seriesKey && `${form.applicationId}/${form.seriesKey}`}
            onChange={(event) => {
              const [applicationId, seriesKey] = event.target.value.split('/');
              set({ applicationId: Number(applicationId), seriesKey });
            }}
          >
            <option value="" disabled>
              Choose a series
            </option>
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
        <label className="field">
          <span>URL</span>
          <input
            required
            type="url"
            placeholder="https://www.youtube.com/@channel"
            value={form.url}
            onChange={(event) => set({ url: event.target.value })}
          />
          <small>A channel or a playlist</small>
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
            checked={form.channelSearch}
            onChange={(event) => set({ channelSearch: event.target.checked })}
          />
          Search the channel for each title first
        </label>
        <small className="muted">Faster for YouTube channels with thousands of videos</small>

        <h3>Matching</h3>
        <label className="field">
          <span>Title Must Contain</span>
          <input {...text('require')} />
          <small>
            A regular expression, usually the name of the show. Use it when a channel has several
            shows, or when episode titles are short
          </small>
        </label>
        <label className="check">
          <input
            type="checkbox"
            checked={form.strictParts}
            onChange={(event) => set({ strictParts: event.target.checked })}
          />
          Skip videos that are only a part
        </label>
        <small className="muted">
          Leaves out titles such as “Part 1/5”, unless the episode is itself called a part
        </small>
        <div className="field">
          <span>Rewrite Video Titles</span>
          <div className="inline">
            <input aria-label="Video title pattern" placeholder="Pattern" {...text('siteMatch')} />
            <input
              aria-label="Video title replacement"
              placeholder="Replacement"
              value={form.siteReplace}
              onChange={(event) => set({ siteReplace: event.target.value })}
            />
          </div>
        </div>
        <div className="field">
          <span>Rewrite Sonarr Titles</span>
          <div className="inline">
            <input
              aria-label="Sonarr title pattern"
              placeholder="Pattern"
              {...text('sonarrMatch')}
            />
            <input
              aria-label="Sonarr title replacement"
              placeholder="Replacement"
              value={form.sonarrReplace}
              onChange={(event) => set({ sonarrReplace: event.target.value })}
            />
          </div>
          <small>Regular expressions, applied before the two titles are compared</small>
        </div>

        <h3>Download</h3>
        <label className="field">
          <span>Format</span>
          <input placeholder="Up to 1080p" {...text('format')} />
          <small>A yt-dlp format selection</small>
        </label>
        <label className="field">
          <span>Subtitles</span>
          <input
            placeholder="en, es"
            value={subtitles}
            onChange={(event) => setSubtitles(event.target.value)}
          />
          <small>Languages to include. Empty for none</small>
        </label>
        <label className="check">
          <input
            type="checkbox"
            checked={form.autoSubtitles}
            onChange={(event) => set({ autoSubtitles: event.target.checked })}
          />
          Accept automatic subtitles
        </label>
        <label className="field">
          <span>Cookies File</span>
          <input placeholder="youtube.txt" {...text('cookiesFile')} />
          <small>The name of a file in the cookies folder, inside the configuration folder</small>
        </label>
      </form>
      {test.data && <TestResult result={test.data} />}
      {problem && <Alert tone="danger">{problem.message}</Alert>}
    </Modal>
  );
}

function TestResult({ result }: { result: StreamTest }) {
  const found = result.episodes.filter((episode) => episode.videos.length);
  return (
    <>
      <Alert tone={found.length ? 'success' : 'warning'}>
        {result.videos} videos. They match {found.length} of {result.episodes.length} missing
        episodes.
      </Alert>
      {found.length === 0 && result.examples.length > 0 && (
        <p className="muted">Videos are called, for example: {result.examples.join(' · ')}</p>
      )}
      <dl className="evidence">
        {found.map((row) => (
          <div key={`${row.season}x${row.episode}`}>
            <dt>
              {row.season}x{String(row.episode).padStart(2, '0')} {row.title}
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
