import { describe, expect, it } from 'vitest';
import { renderLesson } from './markdown';
import { topicOf } from './topics';

describe('уроки и справка', () => {
  it('ссылка на страницу программы открывается только в панели урока', () => {
    const box = document.createElement('div'), seen: string[] = [];
    renderLesson(box, 'Откройте [проект](app:project) и [очередь](app:/jobs).', {}, (p) => p, (q) => seen.push(q));
    box.querySelectorAll('button').forEach((b) => b.click());
    expect(seen).toEqual(['project', '/jobs']);
    renderLesson(box, 'Откройте [проект](app:project).', {}, (p) => p);
    expect(box.querySelectorAll('button, a').length).toBe(0);
    expect(box.textContent).toBe('Откройте проект.');
  });
  it('у каждой рабочей страницы своя статья', () => {
    expect(['/projects', '/projects/a/series', '/sections/x/gray', '/jobs/1', '/jobs', '/jobs/1/borders', '/animals', '/learn/m1'].map(topicOf)).toEqual(['projects', 'series', 'contour', 'result', 'jobs', 'fix', 'animals', 'course']);
  });
});
