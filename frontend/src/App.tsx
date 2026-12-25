import { useEffect, useState } from 'react';
import { createBrowserRouter, Navigate, NavLink, Outlet, RouterProvider, useLocation, useRouteError } from 'react-router-dom';
import { TRAINING } from './api';
import { HereProvider, useHere } from './here';
import { I18n, useT, type Key } from './i18n';
import { LessonDock } from './LessonDock';
import { AccessPage } from './pages/Access';
import { AccountPage } from './pages/Account';
import { AnimalsPage } from './pages/Animals';
import { AtlasEditor } from './pages/AtlasEditor';
import { BordersPage } from './pages/Borders';
import { ComparePage } from './pages/Compare';
import { AtlasPage } from './pages/Atlas';
import { ChecksPage } from './pages/Checks';
import { ConnectionsPage } from './pages/Connections';
import { GrayPage } from './pages/Gray';
import { HelpPage } from './pages/Help';
import { JobPage } from './pages/Job';
import { JobsPage } from './pages/Jobs';
import { LearnPage } from './pages/Learn';
import { LessonPage } from './pages/Lesson';
import { LogsPage } from './pages/Logs';
import { PointsPage } from './pages/Points';
import { ProjectPage, ProjectSectionsPage } from './pages/Project';
import { ProjectsPage } from './pages/Projects';
import { ScalePage } from './pages/Scale';
import { SectionPage } from './pages/Section';
import { SeriesPage } from './pages/Series';
import { SummaryPage } from './pages/Summary';
import { TrashPage } from './pages/Trash';
import { UsersPage } from './pages/Users';
import { WorkersPage } from './pages/Workers';
import { SessionProvider, useSession } from './session';
import { Button, NoticeProvider, Page } from './ui';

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
  const here = useHere();
  const at = useLocation().pathname;
  const link = (to: string, key: Key, exact = false) => <NavLink key={to} to={to} end={exact} className={({ isActive }) => (isActive ? 'nav-link active' : 'nav-link')}>{t(key)}</NavLink>;
  const ours = !!here && at.startsWith('/jobs/'); // результат среза открыт внутри проекта, а не из очереди
  const manage = !ours && ['/jobs', '/workers', '/access', '/users', '/checks', '/trash', '/logs', '/account'].some((p) => at.startsWith(p));
  const [open, setOpen] = useState(() => localStorage.getItem('spinalatlas.manage') === '1');
  return <>{TRAINING && <div className="training-bar"><strong>{t('training.title')}</strong><span>{t('training.bar')}</span><a href="/projects">{t('training.leave')}</a></div>}<div className="shell">
    <aside className="side">
      <div className="brand"><img src="/icon.svg" alt="" width="34" height="34" /><div><strong>SpinalAtlas</strong><span>{t('app.tagline')}</span></div></div>
      <nav>
        {online && <section>{link('/projects', 'nav.projects', true)}
          {here && <div className="nav-project"><span className="nav-here">{here.name}</span>
            {link(`/projects/${here.id}`, 'nav.overview', true)}<NavLink to={`/projects/${here.id}/sections`} className={({ isActive }) => (isActive || ours || (!!here && at.startsWith('/compare/')) || at.startsWith('/sections/') ? 'nav-link active' : 'nav-link')}>{t('nav.sections')}</NavLink>
            {link(`/projects/${here.id}/series`, 'nav.series')}{link(`/projects/${here.id}/summary`, 'nav.summary')}</div>}
          {link('/animals', 'nav.compare')}{link('/atlas', 'nav.atlas')}</section>}
        <section><h2>{t('nav.learn')}</h2>{TRAINING ? <a className="nav-link" href="/learn">{t('nav.course')}</a> : link('/learn', 'nav.course')}{link('/help', 'nav.help')}</section>
        {client && <section>{link('/connections', 'nav.connections')}</section>}
        {online && <details className="nav-manage" open={open || manage} onToggle={(e) => { const now = e.currentTarget.open; if (now !== (open || manage)) { setOpen(now); localStorage.setItem('spinalatlas.manage', now ? '1' : ''); } }}>
          <summary>{t('nav.manage')}</summary>
          {link('/jobs', 'nav.jobs', !!here)}{link('/workers', 'nav.workers')}{!client && can('admin') && link('/access', 'nav.access')}{can('admin') && me?.auth_required && link('/users', 'nav.users')}
          {link('/checks', 'nav.checks')}{link('/trash', 'nav.trash')}{can('admin') && link('/logs', 'nav.logs')}{!client && me?.auth_required && link('/account', 'nav.account')}</details>}
      </nav>
      <footer>
        {client && <p>{health.server ? t('app.client', { name: health.server.name }) : t('app.noServer')}</p>}
        {me?.auth_required && me.user && <p>{me.user.name}, {me.roles[me.user.role]}</p>}
        <div className="actions">
          {!client && me?.auth_required && <Button small onClick={() => void logout()}>{t('login.exit')}</Button>}
          <Button small kind="quiet" onClick={toggle} aria-label={t('app.theme')} title={t('app.theme')}>◐</Button><span className="hint" title={health.build && t('app.build', { build: health.build })}>{health.version}{health.build && <><br />{health.build}</>}</span>
        </div>
      </footer>
    </aside>
    <main><Outlet /></main>
  </div>{TRAINING && <LessonDock />}</>;
}

function Home() {
  const { health } = useSession();
  return health.mode === 'client' && !health.server ? <ConnectionsPage /> : <Navigate to="/projects" replace />;
}
function Missing() { return <div className="page"><p className="problem">{useT()('app.notFound')}</p></div>; }

/** Ошибка на одной странице не должна уносить меню: остальное продолжает работать. */
function Broken() {
  const t = useT(), e = useRouteError();
  return <Page title={t('error')}><p className="problem">{t('app.broken')}</p><pre className="summary">{e instanceof Error ? e.message : String(e)}</pre><Button kind="main" onClick={() => location.reload()}>{t('app.reload')}</Button></Page>;
}

const router = createBrowserRouter([{
  element: <Shell />,
  children: [{ errorElement: <Broken />, children: [
    { path: '/', element: <Home /> }, { path: '/projects', element: <ProjectsPage /> }, { path: '/projects/:pid', element: <ProjectPage /> }, { path: '/projects/:pid/sections', element: <ProjectSectionsPage /> }, { path: '/projects/:pid/series', element: <SeriesPage /> }, { path: '/projects/:pid/summary', element: <SummaryPage /> }, { path: '/animals', element: <AnimalsPage /> }, { path: '/sections/:id/scale', element: <ScalePage /> },
    { path: '/sections', element: <Navigate to="/projects" replace /> }, { path: '/sections/:id', element: <SectionPage /> },
    { path: '/sections/:id/gray', element: <GrayPage /> }, { path: '/sections/:id/points', element: <PointsPage kind="points" /> }, { path: '/sections/:id/control', element: <PointsPage kind="control" /> }, { path: '/compare/:a/:b', element: <ComparePage /> },
    { path: '/jobs', element: <JobsPage /> }, { path: '/jobs/:id', element: <JobPage /> }, { path: '/jobs/:id/borders', element: <BordersPage /> }, { path: '/atlas', element: <AtlasPage /> }, { path: '/atlas/:id', element: <AtlasEditor /> },
    { path: '/learn', element: <LearnPage /> }, { path: '/learn/:id', element: <LessonPage /> }, { path: '/checks', element: <ChecksPage /> }, { path: '/workers', element: <WorkersPage /> }, { path: '/connections', element: <ConnectionsPage /> },
    { path: '/users', element: <UsersPage /> }, { path: '/access', element: <AccessPage /> }, { path: '/logs', element: <LogsPage /> }, { path: '/trash', element: <TrashPage /> }, { path: '/help', element: <HelpPage /> }, { path: '/help/:topic', element: <HelpPage /> }, { path: '/account', element: <AccountPage /> }, { path: '*', element: <Missing /> },
  ] }],
}], { basename: TRAINING ? '/training' : '/' });

export const App = () => <I18n><NoticeProvider><SessionProvider><HereProvider><RouterProvider router={router} /></HereProvider></SessionProvider></NoticeProvider></I18n>;
