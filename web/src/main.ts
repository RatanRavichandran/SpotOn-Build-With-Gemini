import { getTheme, setTheme, themeToggle } from "./theme";
import "./hearthly/hearthly.css";
import "./styles.css";
import sprite from "./hearthly/sprite.svg?raw";
import { el } from "./dom";
import { captureJudgeToken } from "./judge";
import { startRouter } from "./router";
import { renderCall } from "./views/call";
import { renderLanding } from "./views/landing";
import { renderProjectAsk } from "./views/project-ask";
import { renderManager } from "./views/manager";
import { placeholder } from "./views/placeholder";
import { renderResults } from "./views/results";

setTheme(getTheme()); // before first paint, so a stored dark choice never flashes light
captureJudgeToken(); // before routing, so the token never stays in the address bar

// Hearthly (hearthly@1.0.0): the shared icon sprite and the page shell around every view.
document.body.classList.add("hy");
document.body.insertAdjacentHTML("afterbegin", sprite);
const app = document.getElementById("app")!;
const view = el("div", { class: "view" });
const link = (href: string, label: string) => el("a", { class: "hy-link", href, "data-link": true }, label);
const nav = el("nav", { class: "hy-nav", "aria-label": "Main" }, link("/", "Start"), link("/ask", "Ask about the project"), link("/results", "Results"));
const logo = el("a", { class: "hy-logo", href: "/", "data-link": true });
logo.innerHTML = '<svg aria-hidden="true"><use href="#hy-s-logo"/></svg>Spot On';
const header = el("header", { class: "hy-hdr shell-hdr" }, el("div", { class: "hy-wrap hy-hdr__in" }, logo, nav));
const footer = el("footer", { class: "shell-foot" }, el("div", { class: "hy-wrap" },
  el("p", {}, "Spot On is a hackathon prototype built with Gemini. All store data, customers and calls are invented."),
  el("p", { class: "small" }, "The call analyst is also registered in Gemini Enterprise."),
  themeToggle()));
app.append(header, view, footer);
const mark = () => {
  document.body.dataset.route = location.pathname === "/" ? "start" : location.pathname.split("/")[1];
  nav.querySelectorAll("a").forEach((a) => {
    if (a.getAttribute("href") === location.pathname) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  });
};

startRouter(
  view,
  [
    { pattern: "/", render: renderLanding },
    { pattern: "/call", render: renderCall },
    { pattern: "/manager/:id", render: renderManager },
    { pattern: "/summary/:id", render: (c) => placeholder(c, "After-call summary", "Task 13") },
    { pattern: "/ask", render: renderProjectAsk },
    { pattern: "/results", render: renderResults },
  ],
  ({ root }) => {
    root.append(
      el("main", { class: "page narrow" }, el("h1", {}, "Page not found"),
        el("p", {}, el("a", { href: "/", "data-link": true }, "Back to the start"))),
    );
  },
  mark,
);
