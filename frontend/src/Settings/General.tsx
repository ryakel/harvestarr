import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { type FormEvent, useState } from 'react';
import { type GeneralSettings, request, useGeneralSettings, useStatus } from '../api';
import { Alert, PageContent } from '../Components/ui';
import { type Theme, applyTheme, useStored } from '../preferences';

export function General() {
  const [shown, setShown] = useState(false);
  const { data: status } = useStatus();
  const { data: settings, error: problem } = useGeneralSettings();
  const { data, error } = useQuery({
    queryKey: ['apikey'],
    queryFn: () => request<{ apiKey: string }>('GET', 'system/apikey'),
    enabled: shown,
    gcTime: 0,
  });
  return (
    <PageContent title="General">
      {problem && <Alert tone="danger">{problem.message}</Alert>}
      {settings && (
        <GeneralForm
          key={JSON.stringify(settings)}
          saved={settings}
          frozen={status?.demo ?? true}
        />
      )}
      <h2 className="section-title">Security</h2>
      <div className="field">
        <span>API Key</span>
        <div className="inline">
          <input readOnly aria-label="API key" value={shown ? (data?.apiKey ?? '') : '•'.repeat(32)} />
          <button type="button" className="button" onClick={() => setShown(!shown)}>
            {shown ? 'Hide' : 'Show'}
          </button>
        </div>
        <small>For scripts and monitors. Send it as the X-Api-Key header.</small>
      </div>
      {error && <Alert tone="danger">{error.message}</Alert>}
      <h2 className="section-title">Host</h2>
      <p>URL base: {status?.urlBase || 'none'}</p>
      <p className="muted">
        The URL base, port and trusted proxies are needed before this page can open, so they are
        HARVESTARR_ environment variables.
      </p>
    </PageContent>
  );
}

const VARIABLES = {
  scanIntervalMinutes: 'scan_interval_minutes',
  logLevel: 'log_level',
  stagingDir: 'staging_dir',
  streamDomains: 'stream_domains',
};

function GeneralForm({ saved, frozen }: { saved: GeneralSettings; frozen: boolean }) {
  const client = useQueryClient();
  const [form, setForm] = useState(saved);
  const [sites, setSites] = useState(saved.streamDomains.join(', '));
  const save = useMutation({
    mutationFn: () =>
      request('PUT', 'system/settings', {
        ...form,
        streamDomains: sites
          .split(',')
          .map((name) => name.trim())
          .filter(Boolean),
      }),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ['general'] });
      await client.invalidateQueries({ queryKey: ['status'] });
      await client.invalidateQueries({ queryKey: ['tasks'] });
    },
  });
  const set = (changes: Partial<GeneralSettings>) => setForm({ ...form, ...changes });
  const changed =
    JSON.stringify(form) !== JSON.stringify(saved) || sites !== saved.streamDomains.join(', ');
  const locked = (name: keyof typeof VARIABLES) => saved.locked.includes(VARIABLES[name]);
  const help = (name: keyof typeof VARIABLES, text: string) => (
    <small>
      {locked(name) ? `Set by HARVESTARR_${VARIABLES[name].toUpperCase()}. Remove that to change it here` : text}
    </small>
  );
  return (
    <form
      onSubmit={(event: FormEvent) => {
        event.preventDefault();
        save.mutate();
      }}
    >
      <fieldset disabled={frozen} className="plain">
        <h2 className="section-title">Scanning</h2>
        <label className="field">
          <span>Minutes Between Scans</span>
          <input
            type="number"
            min={5}
            max={43200}
            required
            disabled={locked('scanIntervalMinutes')}
            value={form.scanIntervalMinutes}
            onChange={(event) => set({ scanIntervalMinutes: Math.floor(+event.target.value) })}
          />
          {help(
            'scanIntervalMinutes',
            'At least 5. With automatic streams, each scan also looks for their missing episodes'
          )}
        </label>
        <h2 className="section-title">Downloads</h2>
        <label className="field">
          <span>Staging Folder</span>
          <input
            placeholder="/staging"
            disabled={locked('stagingDir')}
            value={form.stagingDir ?? ''}
            onChange={(event) => set({ stagingDir: event.target.value || null })}
          />
          {help(
            'stagingDir',
            'Where videos wait for Sonarr or Radarr, which must be able to read it too. Keep it outside your library. In Docker, mount it first'
          )}
        </label>
        <label className="field">
          <span>Allowed Sites</span>
          <input
            required
            disabled={locked('streamDomains')}
            value={sites}
            onChange={(event) => setSites(event.target.value)}
          />
          {help(
            'streamDomains',
            'Streams can only use these. yt-dlp must know the site, and you must be allowed to download from it'
          )}
        </label>
        <h2 className="section-title">Logging</h2>
        <label className="field">
          <span>Log Level</span>
          <select
            disabled={locked('logLevel')}
            value={form.logLevel}
            onChange={(event) => set({ logLevel: event.target.value })}
          >
            <option value="DEBUG">Debug</option>
            <option value="INFO">Info</option>
            <option value="WARNING">Warning</option>
            <option value="ERROR">Error</option>
            <option value="CRITICAL">Critical</option>
          </select>
          {help('logLevel', 'Debug writes the most')}
        </label>
        {save.error && <Alert tone="danger">{save.error.message}</Alert>}
        <button type="submit" className="button button-primary" disabled={save.isPending || !changed}>
          Save Settings
        </button>
      </fieldset>
    </form>
  );
}

export function UiSettings() {
  const [theme, setTheme] = useStored<Theme>('theme', 'auto');
  return (
    <PageContent title="UI">
      <h2 className="section-title">Style</h2>
      <label className="field">
        <span>Theme</span>
        <select
          value={theme}
          onChange={(event) => {
            const next = event.target.value as Theme;
            setTheme(next);
            applyTheme(next);
          }}
        >
          <option value="auto">Auto</option>
          <option value="light">Light</option>
          <option value="dark">Dark</option>
        </select>
        <small>Saved in this browser. Auto follows your device.</small>
      </label>
    </PageContent>
  );
}
