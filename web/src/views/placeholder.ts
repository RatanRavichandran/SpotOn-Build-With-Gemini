import { el } from "../dom";
import type { RouteContext } from "../router";

export function placeholder({ root }: RouteContext, title: string, task: string): void {
  root.append(
    el("main", { class: "page narrow" },
      el("h1", {}, title),
      el("p", { class: "muted" }, `Coming in a later step (${task}).`),
      el("p", {}, el("a", { href: "/", "data-link": true }, "Back to the start"))),
  );
}
