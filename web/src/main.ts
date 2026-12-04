import "./styles.css";
import { el } from "./dom";
import { captureJudgeToken } from "./judge";
import { startRouter } from "./router";
import { renderCall } from "./views/call";
import { renderAsk } from "./views/ask";
import { renderLanding } from "./views/landing";
import { renderManager } from "./views/manager";
import { placeholder } from "./views/placeholder";
import { renderResults } from "./views/results";

captureJudgeToken(); // before routing, so the token never stays in the address bar

startRouter(
  document.getElementById("app")!,
  [
    { pattern: "/", render: renderLanding },
    { pattern: "/call", render: renderCall },
    { pattern: "/manager/:id", render: renderManager },
    { pattern: "/summary/:id", render: (c) => placeholder(c, "After-call summary", "Task 13") },
    { pattern: "/ask", render: renderAsk },
    { pattern: "/results", render: renderResults },
  ],
  ({ root }) => {
    root.append(
      el("main", { class: "page narrow" }, el("h1", {}, "Page not found"),
        el("p", {}, el("a", { href: "/", "data-link": true }, "Back to the start"))),
    );
  },
);
