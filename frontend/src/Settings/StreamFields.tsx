import type { ReactNode } from 'react';
import { type SettingsGroup, type StreamSettings, useCookies } from '../api';

export const NEW_SETTINGS: StreamSettings = {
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
  username: null,
  password: null,
  oldestFirst: true,
  offsetMinutes: 0,
};

export const GROUPS: Record<SettingsGroup, string> = {
  search: 'Channel search',
  order: 'Order',
  matching: 'Matching rules',
  parts: 'Parts',
  offset: 'Wait after air date',
  format: 'Format',
  subtitles: 'Subtitles',
  cookies: 'Cookies file',
  login: 'Login',
};

const DAY = 1440;

/** The settings a stream can have of its own, or take from shared settings. */
export function StreamFields({
  form,
  set,
  inherit = [],
  hasPassword,
  movies = false,
}: {
  form: StreamSettings;
  set: (changes: Partial<StreamSettings>) => void;
  inherit?: SettingsGroup[];
  hasPassword: boolean;
  movies?: boolean;
}) {
  const { data: cookies } = useCookies();
  const files = new Set(cookies?.map((file) => file.name));
  if (form.cookiesFile) files.add(form.cookiesFile);
  const own = (group: SettingsGroup, field: ReactNode) => !inherit.includes(group) && field;
  const text = (
    key: 'sonarrMatch' | 'siteMatch' | 'require' | 'format' | 'username'
  ) => ({
    value: form[key] ?? '',
    onChange: (event: { target: { value: string } }) => set({ [key]: event.target.value || null }),
  });
  const offset = (days: number, rest: number) =>
    set({ offsetMinutes: Math.min(days, 365) * DAY + rest });
  const days = Math.floor(form.offsetMinutes / DAY);
  const rest = form.offsetMinutes % DAY;
  return (
    <>
      <h3>Matching</h3>
      {own(
        'search',
        <>
          <label className="check">
            <input
              type="checkbox"
              checked={form.channelSearch}
              onChange={(event) => set({ channelSearch: event.target.checked })}
            />
            Search the channel for each title first
          </label>
          <small className="muted">Faster for YouTube channels with thousands of videos</small>
        </>
      )}
      {own(
        'order',
        <label className="field">
          <span>If Several Match</span>
          <select
            value={form.oldestFirst ? 'oldest' : 'newest'}
            onChange={(event) => set({ oldestFirst: event.target.value === 'oldest' })}
          >
            <option value="oldest">Take the last in the list, usually the oldest</option>
            <option value="newest">Take the first in the list, usually the newest</option>
          </select>
        </label>
      )}
      {own(
        'matching',
        <>
          <label className="field">
            <span>Title Must Contain</span>
            <input {...text('require')} />
            <small>
              {movies
                ? 'A regular expression, such as “full movie”, if the channel has other videos too'
                : 'A regular expression, usually the name of the show. Use it when a channel has several shows, or when episode titles are short'}
            </small>
          </label>
          <div className="field">
            <span>Rewrite Video Titles</span>
            <div className="inline">
              <input
                aria-label="Video title pattern"
                placeholder="Pattern"
                {...text('siteMatch')}
              />
              <input
                aria-label="Video title replacement"
                placeholder="Replacement"
                value={form.siteReplace}
                onChange={(event) => set({ siteReplace: event.target.value })}
              />
            </div>
          </div>
          <div className="field">
            <span>Rewrite {movies ? 'Radarr' : 'Sonarr'} Titles</span>
            <div className="inline">
              <input
                aria-label={`${movies ? 'Radarr' : 'Sonarr'} title pattern`}
                placeholder="Pattern"
                {...text('sonarrMatch')}
              />
              <input
                aria-label={`${movies ? 'Radarr' : 'Sonarr'} title replacement`}
                placeholder="Replacement"
                value={form.sonarrReplace}
                onChange={(event) => set({ sonarrReplace: event.target.value })}
              />
            </div>
            <small>Regular expressions, applied before the two titles are compared</small>
          </div>
        </>
      )}
      {own(
        'parts',
        <>
          <label className="check">
            <input
              type="checkbox"
              checked={form.strictParts}
              onChange={(event) => set({ strictParts: event.target.checked })}
            />
            Skip videos that are only a part
          </label>
          <small className="muted">
            Leaves out titles such as “Part 1/5”, unless the {movies ? 'movie' : 'episode'} is itself called a part
          </small>
        </>
      )}

      <h3>Download</h3>
      {!movies && own(
        'offset',
        <div className="field">
          <span>Wait After Air Date</span>
          <div className="inline">
            <label>
              <input
                type="number"
                min={0}
                max={364}
                aria-label="Days to wait"
                value={days}
                onChange={(event) => offset(Math.max(0, Math.floor(+event.target.value)), rest)}
              />{' '}
              days
            </label>
            <label>
              <input
                type="number"
                min={0}
                max={23.75}
                step={0.25}
                aria-label="Hours to wait"
                value={rest / 60}
                onChange={(event) =>
                  offset(
                    days,
                    Math.min(DAY - 1, Math.max(0, Math.round(+event.target.value * 60)))
                  )
                }
              />{' '}
              hours
            </label>
          </div>
          <small>For automatic downloads, when videos appear later than Sonarr says</small>
        </div>
      )}
      {own(
        'format',
        <label className="field">
          <span>Format</span>
          <input placeholder="The default under Options" {...text('format')} />
          <small>A yt-dlp format selection</small>
        </label>
      )}
      {own(
        'subtitles',
        <>
          <label className="field">
            <span>Subtitles</span>
            <input
              placeholder="en, es"
              defaultValue={form.subtitles.join(', ')}
              onChange={(event) =>
                set({
                  subtitles: event.target.value
                    .split(',')
                    .map((code) => code.trim())
                    .filter(Boolean),
                })
              }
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
        </>
      )}
      {own(
        'cookies',
        <label className="field">
          <span>Cookies File</span>
          <select
            value={form.cookiesFile ?? ''}
            onChange={(event) => set({ cookiesFile: event.target.value || null })}
          >
            <option value="">None</option>
            {[...files].map((name) => (
              <option key={name}>{name}</option>
            ))}
          </select>
          <small>Add files under Cookies Files on the Streams page</small>
        </label>
      )}
      {own(
        'login',
        <>
          <label className="field">
            <span>Site Username</span>
            <input autoComplete="off" {...text('username')} />
            <small>Only for sites that take one. YouTube needs a cookies file instead</small>
          </label>
          {form.username && (
            <label className="field">
              <span>Site Password</span>
              <input
                type="password"
                autoComplete="new-password"
                placeholder={hasPassword ? 'Unchanged' : ''}
                value={form.password ?? ''}
                onChange={(event) => set({ password: event.target.value || null })}
              />
            </label>
          )}
        </>
      )}
    </>
  );
}
