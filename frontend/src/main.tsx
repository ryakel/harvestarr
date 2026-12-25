import '@fontsource/roboto/latin-400.css';
import '@fontsource/roboto/latin-500.css';
import './styles.css';
import { config } from '@fortawesome/fontawesome-svg-core';
import '@fortawesome/fontawesome-svg-core/styles.css';
import { QueryCache, QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router';
import { ApiError, urlBase, useSession } from './api';
import { Alert, Loading } from './Components/ui';
import { Shell } from './Components/Shell';
import { Library } from './Library/Library';
import { Lists } from './Library/Lists';
import { Login } from './Login';
import { History } from './Activity/History';
import { Queue } from './Activity/Queue';
import { Calendar } from './Calendar';
import { applyTheme, storedTheme } from './preferences';
import { Applications } from './Settings/Applications';
import { Notifications } from './Settings/Notifications';
import { Sources } from './Settings/Sources';
import { Streams } from './Settings/Streams';
import { General, UiSettings } from './Settings/General';
import { Events, Status, Tasks } from './System/System';
import { Collections } from './Wanted/Collections';
import { Missing } from './Wanted/Missing';
import { Requests } from './Wanted/Requests';

config.autoAddCss = false;
applyTheme(storedTheme());

const client: QueryClient = new QueryClient({
  queryCache: new QueryCache({
    // An expired login shows the login page, wherever it is noticed.
    onError: (error) => {
      if (error instanceof ApiError && error.status === 401) {
        void client.invalidateQueries({ queryKey: ['session'] });
      }
    },
  }),
  defaultOptions: {
    queries: {
      retry: (count, error) => count < 2 && !(error instanceof ApiError && error.status in { 400: 1, 401: 1, 403: 1, 404: 1 }),
      staleTime: 5000,
    },
  },
});

function App() {
  const { data: session, error } = useSession();
  if (!session) {
    return error ? <Alert tone="danger">{error.message}</Alert> : <Loading />;
  }
  if (!session.authenticated) {
    return <Login setup={session.setupRequired} />;
  }
  return (
    <Shell demo={session.demo}>
      <Routes>
        <Route path="/wanted/movies" element={<Missing key="movie" kind="movie" />} />
        <Route path="/wanted/episodes" element={<Missing key="episode" kind="episode" />} />
        <Route path="/wanted/collections" element={<Collections />} />
        <Route path="/wanted/requests" element={<Requests />} />
        <Route path="/library/movies" element={<Library key="movie" kind="movie" />} />
        <Route path="/library/series" element={<Library key="series" kind="series" />} />
        <Route path="/library/lists" element={<Lists />} />
        <Route path="/calendar" element={<Calendar />} />
        <Route path="/activity/queue" element={<Queue />} />
        <Route path="/activity/history" element={<History />} />
        <Route path="/settings/applications" element={<Applications />} />
        <Route path="/settings/sources" element={<Sources />} />
        <Route path="/settings/streams" element={<Streams />} />
        <Route path="/settings/notifications" element={<Notifications />} />
        <Route path="/settings/general" element={<General />} />
        <Route path="/settings/ui" element={<UiSettings />} />
        <Route path="/system/status" element={<Status />} />
        <Route path="/system/tasks" element={<Tasks />} />
        <Route path="/system/events" element={<Events />} />
        <Route path="*" element={<Navigate to="/wanted/movies" replace />} />
      </Routes>
    </Shell>
  );
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={client}>
      <BrowserRouter basename={urlBase || '/'}>
        <App />
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>
);
