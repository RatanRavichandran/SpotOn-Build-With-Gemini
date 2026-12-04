import "./styles.css";
import { el } from "./dom";
import { startRouter } from "./router";
import { renderCall } from "./views/call";
import { renderLanding } from "./views/landing";
import { placeholder } from "./views/placeholder";

startRouter(
  document.getElementById("app")!,
  [
    { pattern: "/", render: renderLanding },
    { pattern: "/call", render: renderCall },
    { pattern: "/manager/:id", render: (c) => placeholder(c, "Manager view", "Task 10") },
    { pattern: "/summary/:id", render: (c) => placeholder(c, "After-call summary", "Task 13") },
    { pattern: "/ask", render: (c) => placeholder(c, "Ask about all calls", "Task 14") },
    { pattern: "/results", render: (c) => placeholder(c, "Results", "Task 15") },
  ],
  ({ root }) => {
    root.append(
      el("main", { class: "page narrow" }, el("h1", {}, "Page not found"),
        el("p", {}, el("a", { href: "/", "data-link": true }, "Back to the start"))),
    );
  },
);
