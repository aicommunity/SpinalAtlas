/** Какая статья справки объясняет страницу. */
const TOPICS: [RegExp, string][] = [[/^\/projects\/[^/]+\/series/, 'series'], [/^\/projects\/[^/]+\/summary/, 'summary'], [/^\/projects\/[^/]+\/sections/, 'sections'], [/^\/projects/, 'projects'], [/\/gray$/, 'contour'], [/\/points$/, 'neurons'], [/\/control$/, 'control'],
  [/^\/jobs\/[^/]+\/borders/, 'fix'], [/^\/jobs\/./, 'result'], [/^\/compare\//, 'result'], [/^\/sections\//, 'sections'], [/^\/animals/, 'animals'], [/^\/atlas/, 'atlas'], [/^\/(jobs|logs)/, 'jobs'], [/^\/workers/, 'workers'], [/^\/(access|users|account|connections)/, 'access'], [/^\/trash/, 'sections'], [/^\/checks/, 'checks'], [/^\/learn/, 'course']];
export const topicOf = (path: string) => TOPICS.find(([r]) => r.test(path))?.[1];
