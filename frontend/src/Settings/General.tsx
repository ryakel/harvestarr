import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { request, useStatus } from '../api';
import { Alert, PageContent } from '../Components/ui';
import { type Theme, applyTheme, useStored } from '../preferences';

export function General() {
  const [shown, setShown] = useState(false);
  const { data: status } = useStatus();
  const { data, error } = useQuery({
    queryKey: ['apikey'],
    queryFn: () => request<{ apiKey: string }>('GET', 'system/apikey'),
    enabled: shown,
    gcTime: 0,
  });
  return (
    <PageContent title="General">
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
        The URL base, port and scan interval are set with HARVESTARR_ environment variables.
      </p>
    </PageContent>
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
