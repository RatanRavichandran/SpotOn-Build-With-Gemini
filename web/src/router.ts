import type { View } from "./dom";

export interface RouteContext {
  root: HTMLElement;
  params: Record<string, string>;
  query: URLSearchParams;
}
export type Route = { pattern: string; render: (ctx: RouteContext) => View | void };

function match(pattern: string, path: string): Record<string, string> | null {
  const a = pattern.split("/").filter(Boolean);
  const b = path.split("/").filter(Boolean);
  if (a.length !== b.length) return null;
  const params: Record<string, string> = {};
  for (let i = 0; i < a.length; i++) {
    if (a[i].startsWith(":")) params[a[i].slice(1)] = decodeURIComponent(b[i]);
    else if (a[i] !== b[i]) return null;
  }
  return params;
}

export function startRouter(root: HTMLElement, routes: Route[], notFound: Route["render"], onRender?: () => void): void {
  let current: View | void;
  const render = () => {
    current?.dispose?.();
    root.replaceChildren();
    onRender?.();
    const query = new URLSearchParams(location.search);
    for (const r of routes) {
      const params = match(r.pattern, location.pathname);
      if (params) {
        current = r.render({ root, params, query });
        return;
      }
    }
    current = notFound({ root, params: {}, query });
  };

  // Links marked data-link navigate with the history API; the render runs inside the click
  // handler so views that need a user gesture (audio) still have one.
  document.addEventListener("click", (e) => {
    const a = (e.target as Element).closest<HTMLAnchorElement>("a[data-link]");
    if (!a || e.defaultPrevented || e.metaKey || e.ctrlKey || e.shiftKey) return;
    e.preventDefault();
    history.pushState(null, "", a.getAttribute("href")!);
    render();
  });
  window.addEventListener("popstate", render);
  render();
}
