import type { IconDefinition } from '@fortawesome/fontawesome-svg-core';
import { FontAwesomeIcon } from '@fortawesome/react-fontawesome';
import {
  faBars,
  faCalendarDays,
  faClock,
  faExclamationTriangle,
  faFilm,
  faGears,
  faLaptop,
  faRightFromBracket,
  faWheatAwn,
} from '@fortawesome/free-solid-svg-icons';
import { type ReactNode, useEffect, useState } from 'react';
import { NavLink, useLocation } from 'react-router';
import {
  isActive,
  request,
  urlBase,
  useDownloads,
  useHealth,
  useRefreshAfterScans,
  useSeerr,
  useSummary,
  useWaitingRequests,
} from '../api';

interface Item {
  title: string;
  to: string;
  badge?: number;
}

interface Section {
  title: string;
  icon: IconDefinition;
  prefix: string;
  badge?: number;
  badgeTone?: string;
  children: Item[];
}

function useSections(): Section[] {
  const { data: summary } = useSummary();
  const { data: health } = useHealth();
  const { data: seerr } = useSeerr();
  const { data: requests } = useWaitingRequests();
  const active = useDownloads().data?.filter(isActive).length;
  return [
    {
      title: 'Wanted',
      icon: faExclamationTriangle,
      prefix: '/wanted',
      badge: summary && summary.movies + summary.episodes,
      children: [
        { title: 'Missing Movies', to: '/wanted/movies', badge: summary?.movies },
        { title: 'Missing Episodes', to: '/wanted/episodes', badge: summary?.episodes },
        { title: 'Incomplete Collections', to: '/wanted/collections', badge: summary?.collections },
        ...(seerr
          ? [{ title: 'Requests', to: '/wanted/requests', badge: requests?.waiting }]
          : []),
      ],
    },
    {
      title: 'Library',
      icon: faFilm,
      prefix: '/library',
      children: [
        { title: 'Movies', to: '/library/movies' },
        { title: 'Series', to: '/library/series' },
        { title: 'Lists', to: '/library/lists' },
      ],
    },
    { title: 'Calendar', icon: faCalendarDays, prefix: '/calendar', children: [] },
    {
      title: 'Activity',
      icon: faClock,
      prefix: '/activity',
      badge: active,
      children: [
        { title: 'Queue', to: '/activity/queue', badge: active },
        { title: 'History', to: '/activity/history' },
      ],
    },
    {
      title: 'Settings',
      icon: faGears,
      prefix: '/settings',
      children: [
        { title: 'Applications', to: '/settings/applications' },
        { title: 'Sources', to: '/settings/sources' },
        { title: 'Streams', to: '/settings/streams' },
        { title: 'Notifications', to: '/settings/notifications' },
        { title: 'General', to: '/settings/general' },
        { title: 'UI', to: '/settings/ui' },
      ],
    },
    {
      title: 'System',
      icon: faLaptop,
      prefix: '/system',
      badge: health?.length,
      badgeTone: health?.some((item) => item.type === 'error') ? 'danger' : 'warning',
      children: [
        { title: 'Status', to: '/system/status', badge: health?.length },
        { title: 'Tasks', to: '/system/tasks' },
        { title: 'Events', to: '/system/events' },
      ],
    },
  ];
}

function Badge({ count, tone = 'info' }: { count?: number; tone?: string }) {
  return count ? <span className={`badge label-${tone}`}>{count}</span> : null;
}

export function Shell({ demo, children }: { demo: boolean; children: ReactNode }) {
  const { pathname } = useLocation();
  const [open, setOpen] = useState(false);
  const sections = useSections();
  useRefreshAfterScans();
  useEffect(() => setOpen(false), [pathname]);

  const logout = async () => {
    await request('POST', 'auth/logout');
    // A full page load, so nothing from the library stays in memory or on screen.
    window.location.assign(`${urlBase}/`);
  };

  return (
    <div className="page" onKeyDown={(event) => event.key === 'Escape' && setOpen(false)}>
      <header className="page-header">
        <button
          type="button"
          className="hamburger"
          aria-label="Menu"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          <FontAwesomeIcon icon={faBars} />
        </button>
        <NavLink to="/wanted/movies" className="logo">
          <FontAwesomeIcon icon={faWheatAwn} />
          <span>Harvestarr</span>
        </NavLink>
        <div className="header-right">
          {demo ? (
            <span className="demo-tag" title="Every title here is invented">
              Demo data
            </span>
          ) : (
            <button type="button" className="header-button" onClick={logout} title="Log Out">
              <FontAwesomeIcon icon={faRightFromBracket} />
              <span className="visually-hidden">Log Out</span>
            </button>
          )}
        </div>
      </header>
      <div className="page-main">
        <nav className={`sidebar ${open ? 'open' : ''}`} aria-label="Main">
          {sections.map((section) => {
            const active = pathname.startsWith(section.prefix);
            return (
              <div key={section.title} className={`nav-section ${active ? 'active' : ''}`}>
                <NavLink
                  to={section.children[0]?.to ?? section.prefix}
                  className="nav-parent"
                  aria-expanded={section.children.length ? active : undefined}
                >
                  <FontAwesomeIcon icon={section.icon} fixedWidth />
                  <span>{section.title}</span>
                  {!active && <Badge count={section.badge} tone={section.badgeTone} />}
                </NavLink>
                {active &&
                  section.children.map((item) => (
                    <NavLink key={item.to} to={item.to} className="nav-child">
                      <span>{item.title}</span>
                      <Badge count={item.badge} tone={section.badgeTone} />
                    </NavLink>
                  ))}
              </div>
            );
          })}
        </nav>
        {open && <div className="scrim" onClick={() => setOpen(false)} />}
        <div className="page-content">{children}</div>
      </div>
    </div>
  );
}
