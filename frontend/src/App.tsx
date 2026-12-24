import { useEffect, useState } from 'react';
import { createBrowserRouter, NavLink, Outlet, RouterProvider } from 'react-router-dom';
import { I18n, useT, type Key } from './i18n';
import { AccountPage } from './pages/Account';
import { AtlasEditor } from './pages/AtlasEditor';
import { AtlasPage } from './pages/Atlas';
import { ChecksPage } from './pages/Checks';
import { ConnectionsPage } from './pages/Connections';
import { GrayPage } from './pages/Gray';
import { JobPage } from './pages/Job';
import { JobsPage } from './pages/Jobs';
import { LearnPage } from './pages/Learn';
import { LessonPage } from './pages/Lesson';
import { LogsPage } from './pages/Logs';
import { PointsPage } from './pages/Points';
import { SectionPage } from './pages/Section';
import { SectionsPage } from './pages/Sections';
import { UsersPage } from './pages/Users';
import { WorkersPage } from './pages/Workers';
import { SessionProvider, useSession } from './session';
import { Button, NoticeProvider } from './ui';

function useTheme() {
  const [dark, setDark] = useState(() => (localStorage.getItem('spinalatlas.theme') ?? (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')) === 'dark');
  useEffect(() => { document.documentElement.dataset.theme = dark ? 'dark' : 'light'; }, [dark]);
  return () => { localStorage.setItem('spinalatlas.theme', dark ? 'light' : 'dark'); setDark(!dark); };
}

function Shell() {
  const t = useT();
  const { health, me, can, logout } = useSession();
  const toggle = useTheme();
  const client = health.mode === 'client';
  const online = !client || !!health.server;
  const link = (to: string, key: Key) => <NavLink key={to} to={to} className={({ isActive }) => (isActive ? 'nav-link active' : 'nav-link')}>{t(key)}</NavLink>;
  return <div className="shell">
    <aside className="side">
      <div className="brand"><img src="/icon.svg" alt="" width="34" height="34" /><div><strong>SpinalAtlas</strong><span>{t('app.tagline')}</span></div></div>
      <nav>
        {online && <section><h2>{t('nav.work')}</h2>{link('/sections', 'nav.sections')}{link('/jobs', 'nav.jobs')}{link('/atlas', 'nav.atlas')}{link('/checks', 'nav.checks')}</section>}
        <section><h2>{t('nav.learn')}</h2>{link('/learn', 'nav.course')}</section>
        <section><h2>{t('nav.system')}</h2>
          {client && link('/connections', 'nav.connections')}{online && link('/workers', 'nav.workers')}
          {can('admin') && me?.auth_required && link('/users', 'nav.users')}{can('admin') && link('/logs', 'nav.logs')}{!client && me?.auth_required && link('/account', 'nav.account')}
        </section>
      </nav>
      <footer>
        {client && <p>{health.server ? t('app.client', { name: health.server.name }) : t('app.noServer')}</p>}
        {me?.auth_required && me.user && <p>{me.user.name}, {me.roles[me.user.role]}</p>}
        <div className="actions">
          {!client && me?.auth_required && <Button small onClick={() => void logout()}>{t('login.exit')}</Button>}
          <Button small kind="quiet" onClick={toggle} aria-label={t('app.theme')} title={t('app.theme')}>◐</Button><span className="hint">{health.version}</span>
        </div>
      </footer>
    </aside>
    <main><Outlet /></main>
  </div>;
}

function Home() {
  const { health } = useSession();
  return health.mode === 'client' && !health.server ? <ConnectionsPage /> : <SectionsPage />;
}
function Missing() { return <div className="page"><p className="problem">{useT()('app.notFound')}</p></div>; }

const router = createBrowserRouter([{
  element: <Shell />,
  children: [
    { path: '/', element: <Home /> }, { path: '/sections', element: <SectionsPage /> }, { path: '/sections/:id', element: <SectionPage /> },
    { path: '/sections/:id/gray', element: <GrayPage /> }, { path: '/sections/:id/points', element: <PointsPage /> },
    { path: '/jobs', element: <JobsPage /> }, { path: '/jobs/:id', element: <JobPage /> }, { path: '/atlas', element: <AtlasPage /> }, { path: '/atlas/:id', element: <AtlasEditor /> },
    { path: '/learn', element: <LearnPage /> }, { path: '/learn/:id', element: <LessonPage /> }, { path: '/checks', element: <ChecksPage /> }, { path: '/workers', element: <WorkersPage /> }, { path: '/connections', element: <ConnectionsPage /> },
    { path: '/users', element: <UsersPage /> }, { path: '/logs', element: <LogsPage /> }, { path: '/account', element: <AccountPage /> }, { path: '*', element: <Missing /> },
  ],
}]);

export const App = () => <I18n><NoticeProvider><SessionProvider><RouterProvider router={router} /></SessionProvider></NoticeProvider></I18n>;
