import test, { after, before } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const frontendRoot = path.resolve(__dirname, "..");

let viteServer;
let CompanyPortal;
let FloatingLauncher;
let LiquidGlassModal;
let App;

before(async () => {
  viteServer = await createServer({
    root: frontendRoot,
    logLevel: "silent",
    optimizeDeps: { noDiscovery: true },
    server: {
      middlewareMode: true,
      hmr: false,
    },
    appType: "custom",
  });

  CompanyPortal = (await viteServer.ssrLoadModule("/src/components/CompanyPortal.jsx")).default;
  FloatingLauncher = (await viteServer.ssrLoadModule("/src/components/FloatingLauncher.jsx")).default;
  LiquidGlassModal = (await viteServer.ssrLoadModule("/src/components/LiquidGlassModal.jsx")).default;
  App = (await viteServer.ssrLoadModule("/src/App.jsx")).default;
});

after(async () => {
  await viteServer?.close();
});

test("CompanyPortal renders Meridian Workspace header, welcome hero, and three service cards", () => {
  const html = renderToStaticMarkup(
    React.createElement(CompanyPortal, {
      onOpenAssistant: () => {},
      isAssistantOpen: false,
    })
  );

  assert.equal(html.includes("Meridian Workspace"), true);
  assert.equal(html.includes("Employee Intranet"), true);
  assert.equal(html.includes("Home"), true);
  assert.equal(html.includes("Services"), true);
  assert.equal(html.includes("Resources"), true);
  assert.equal(html.includes("Welcome to"), true);
  assert.equal(html.includes("Meridian"), true);
  assert.equal(html.includes("Workspace"), true);
  assert.equal(html.includes("Your Employee Intranet"), true);
  assert.equal(html.includes("Sarah Jenkins"), true);
  assert.equal(
    html.includes("Your single place for IT support, employee services, and company resources."),
    true
  );
  assert.equal(html.includes("Get IT Help"), true);
  assert.equal(html.includes("View Services"), true);
  assert.equal(html.includes("IT Support"), true);
  assert.equal(html.includes("Employee Services"), true);
  assert.equal(html.includes("Company Resources"), true);
  assert.equal(html.includes("Company Announcements"), false);
  assert.equal(html.includes("portal-shell--dimmed"), false);
});

test("FloatingLauncher renders glass launcher with IT Help Assistant tooltip and hides when assistant is open", () => {
  const closedHtml = renderToStaticMarkup(
    React.createElement(FloatingLauncher, {
      isOpen: false,
      onOpen: () => {},
    })
  );
  assert.equal(closedHtml.includes('aria-label="Open IT Help Assistant"'), true);
  assert.equal(closedHtml.includes('aria-haspopup="dialog"'), true);
  assert.equal(closedHtml.includes("IT Help Assistant"), true);
  assert.equal(closedHtml.includes("floating-launcher-wrap--hidden"), false);

  const openHtml = renderToStaticMarkup(
    React.createElement(FloatingLauncher, {
      isOpen: true,
      onOpen: () => {},
    })
  );
  assert.equal(openHtml.includes("floating-launcher-wrap--hidden"), true);
});

test("LiquidGlassModal renders nothing when closed and centered dialog with wave/caustic layers when open", () => {
  const closedHtml = renderToStaticMarkup(
    React.createElement(
      LiquidGlassModal,
      { isOpen: false, onClose: () => {} },
      React.createElement("div", null, "Chat body")
    )
  );
  assert.equal(closedHtml, "");

  const openHtml = renderToStaticMarkup(
    React.createElement(
      LiquidGlassModal,
      { isOpen: true, onClose: () => {} },
      React.createElement("div", { className: "app-layout app-layout--glass" }, "Chat body")
    )
  );
  assert.equal(openHtml.includes('role="dialog"'), true);
  assert.equal(openHtml.includes('aria-modal="true"'), true);
  assert.equal(openHtml.includes("liquid-caustic-veil"), true);
  assert.equal(openHtml.includes("liquid-waves"), true);
  assert.equal(openHtml.includes("liquid-dialog-shell__refraction"), true);
  assert.equal(openHtml.includes("Chat body"), true);
});

test("App renders enterprise portal and bottom-right launcher initially with dialog closed, and stylesheet handles reduced motion", () => {
  const html = renderToStaticMarkup(React.createElement(App));
  assert.equal(html.includes("Meridian Workspace"), true);
  assert.equal(html.includes('aria-label="Open IT Help Assistant"'), true);
  assert.equal(html.includes('role="dialog"'), false);

  const css = fs.readFileSync(
    path.join(frontendRoot, "src", "styles", "portalGlass.css"),
    "utf8"
  );
  assert.equal(css.includes("@media (prefers-reduced-motion: reduce)"), true);
  assert.equal(css.includes("@keyframes liquidDialogOpen"), true);
  assert.equal(css.includes("@keyframes liquidDialogClose"), true);
  assert.equal(css.includes(".liquid-overlay--open .liquid-dialog-shell"), true);
  assert.equal(css.includes("overflow: clip;"), true);

  const appSource = fs.readFileSync(
    path.join(frontendRoot, "src", "App.jsx"),
    "utf8"
  );
  assert.equal(appSource.includes("scrollIntoView"), false);
  assert.equal(appSource.includes("chatScrollAreaRef"), true);
});
