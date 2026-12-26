import {
  prepareBrowserSession,
  usesBrowserSession,
} from "./pawapp-sdk/browserSession";
/**
 * hostExternals.ts
 *
 * Exposes shared host dependencies and a reactive plugin registry on
 * `window.AIARB` so plugin bundles can register routes and tool renderers
 * without bundling their own copies of React / antd.
 *
 * Call `installHostExternals()` once at application startup (main.tsx).
 */

import React from "react";
import type { harnessNamespace } from "./harnesses";
import i18n from "../i18n";
import ReactDOM from "react-dom";
import type * as antd from "antd";
import type * as antdIcons from "@ant-design/icons";
import { getHostUiDependencies } from "./hostUiDependencies";
import { getApiUrl, getApiToken, getApiBaseUrl } from "../api/config";
import {
  buildAuditNamespace,
  buildMenuNamespace,
  buildRouteNamespace,
  buildSlotNamespace,
  type AIARBAuditNamespace,
  type AIARBMenuNamespace,
  type AIARBRouteNamespace,
  type AIARBSlotNamespace,
} from "./registry/sdk";
import { menuRegistry, routeRegistry } from "./registry/store";
import type {
  Localized,
  HostAgentInfo,
  HostSessionInfo,
  HostThemeMode,
  AIARBChatNamespace,
} from "./types/aiarb";
import { pawSdkFactory } from "./pawapp-sdk";
import type { PawSdkFactory } from "./pawapp-sdk/types";
import {
  memoryBackendNamespace,
  type MemoryBackendNamespace,
} from "./memoryBackends";
import {
  settingsSearchNamespace,
  type SettingsSearchNamespace,
} from "./settingsSearch";

// ─────────────────────────────────────────────────────────────────────────────
// Public types
// ─────────────────────────────────────────────────────────────────────────────

/** Shared host dependencies exposed to plugin bundles via `window.AIARB.host`. */
export interface HostExternals {
  React: typeof React;
  ReactDOM: typeof ReactDOM;
  antd: typeof antd;
  antdIcons: typeof antdIcons;
  apiBaseUrl: string;
  getApiUrl: typeof getApiUrl;
  getApiToken: typeof getApiToken;
  prepareBrowserSession: typeof prepareBrowserSession;
  usesBrowserSession: typeof usesBrowserSession;
  // ── Hooks + helpers attached later by installHostSdk() ─────────────────────
  useTheme?: () => HostThemeMode;
  useLocale?: () => string;
  useSelectedAgent?: () => HostAgentInfo;
  useCurrentSession?: () => HostSessionInfo | null;
  getSelectedAgentId?: () => string;
  getCurrentSessionId?: () => string | null;
  openExternalLink?: (url: string) => void;
  fetch?: (path: string, init?: RequestInit) => Promise<Response>;
}

export interface PluginRouteDeclaration {
  /** Full URL path, e.g. "/plugin/my-plugin/dashboard". */
  path: string;
  component: React.ComponentType;
  /** Sidebar label, resolved in the current Console language. */
  label: Localized<string>;
  /** Optional page/browser title; older declarations retain the path fallback. */
  title?: Localized<string>;
  /** Emoji or short icon text. */
  icon?: string;
  /** Lower number = appears earlier in sidebar. Defaults to 0. */
  priority?: number;
}

/** Internal per-plugin registration record. */
export interface PluginRegistration {
  pluginId: string;
  /** When true, this plugin's tool renderers are treated as fallback defaults.
   *  External (non-builtin) renderers for the same tool name take priority. */
  isBuiltin: boolean;
  routes: PluginRouteDeclaration[];
  toolRenderers: Record<string, React.FC<any>>;
}

// ─────────────────────────────────────────────────────────────────────────────
// PluginSystem — reactive singleton
// ─────────────────────────────────────────────────────────────────────────────

class PluginSystem {
  private records = new Map<string, PluginRegistration>();
  private listeners = new Set<() => void>();

  // ── Write API ───────────────────────────────────────────────────────────

  addRoutes(pluginId: string, routes: PluginRouteDeclaration[]): void {
    const rec = this._record(pluginId);
    rec.routes.push(...routes);
    this._notify();
  }

  addToolRenderers(
    pluginId: string,
    renderers: Record<string, React.FC<any>>,
    options?: { isBuiltin?: boolean },
  ): void {
    const rec = this._record(pluginId);
    if (options?.isBuiltin) rec.isBuiltin = true;
    Object.assign(rec.toolRenderers, renderers);
    this._notify();
  }

  removePlugin(pluginId: string): void {
    if (this.records.delete(pluginId)) this._notify();
  }

  // ── Read API (consumed by PluginContext / usePlugins) ────────────────────

  /** Merged map of all tool renderers across all plugins.
   *  Builtin renderers are applied first, then external plugin renderers
   *  overlay on top — so external plugins take priority over builtins. */
  getToolRenderConfig(): Record<string, React.FC<any>> {
    const builtinRenderers: Record<string, React.FC<any>> = {};
    const externalRenderers: Record<string, React.FC<any>> = {};
    for (const rec of this.records.values()) {
      const target = rec.isBuiltin ? builtinRenderers : externalRenderers;
      Object.assign(target, rec.toolRenderers);
    }
    return { ...builtinRenderers, ...externalRenderers };
  }

  /** Flat list of all page routes across all plugins, sorted by priority. */
  getRoutes(): PluginRouteDeclaration[] {
    const out: PluginRouteDeclaration[] = [];
    for (const rec of this.records.values()) out.push(...rec.routes);
    return out.sort((a, b) => (a.priority ?? 0) - (b.priority ?? 0));
  }

  // ── Subscription ─────────────────────────────────────────────────────────

  /** Subscribe to any registration change. Returns an unsubscribe function. */
  subscribe(fn: () => void): () => void {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  // ── Internals ────────────────────────────────────────────────────────────

  private _record(pluginId: string): PluginRegistration {
    if (!this.records.has(pluginId)) {
      this.records.set(pluginId, {
        pluginId,
        isBuiltin: false,
        routes: [],
        toolRenderers: {},
      });
    }
    return this.records.get(pluginId)!;
  }

  private _notify(): void {
    this.listeners.forEach((fn) => fn());
  }
}

/** Global singleton — imported by PluginContext to subscribe to changes. */
export const pluginSystem = new PluginSystem();

// ─────────────────────────────────────────────────────────────────────────────
// Global declarations
// ─────────────────────────────────────────────────────────────────────────────

/** Namespace object. */
export interface WindowNamespace {
  /** Shared host dependencies (React, antd, API helpers). */
  host: HostExternals;
  /**
   * Mutable module registry. Host modules are registered at startup.
   * Plugins can access and modify module exports to monkey-patch host functions.
   */
  modules: Record<string, Record<string, unknown>>;
  /** Register page routes for a plugin. Translates to menu.add + route.add. */
  registerRoutes?: (pluginId: string, routes: PluginRouteDeclaration[]) => void;
  /** Register tool-call renderers for a plugin. */
  registerToolRender?: (
    pluginId: string,
    renderers: Record<string, React.FC<any>>,
  ) => void;
  /** Console-wide plugin Menu API. Attached by installHostExternals(). */
  menu?: AIARBMenuNamespace;
  /** Console-wide plugin Route API. */
  route?: AIARBRouteNamespace;
  /** Console-wide plugin Slot API (header.left, sider.bottom, …). */
  slot?: AIARBSlotNamespace;
  /** Chat-surface customization API. Attached by installHostSdk(). */
  chat?: AIARBChatNamespace;
  /** Override audit log (debug). Attached by installHostExternals(). */
  audit?: AIARBAuditNamespace;
  /** App-scoped PawApp SDK. */
  paw?: PawSdkFactory;
  /** Memory backend configuration UI contributed by memory plugins. */
  memoryBackends?: MemoryBackendNamespace;
  /** Backend-owned settings, attached by installHostSdk(). */
  harnesses?: typeof harnessNamespace;
  /** Searchable settings metadata contributed by plugins. */
  settingsSearch?: SettingsSearchNamespace;
}

declare global {
  interface Window {
    AIARB: WindowNamespace;
    /** Historical camel-case spelling; always the same object as AIARB. */
    AIArb: WindowNamespace;
  }
}

// ─────────────────────────────────────────────────────────────────────────────
// Install (call once in main.tsx)
// ─────────────────────────────────────────────────────────────────────────────

/**
 * Synthesize the `plugins-group` parent menu the first time a legacy
 * `registerRoutes` call lands. Idempotent via menuRegistry snapshot check —
 * if a plugin (or test) has already created `plugins-group` (via the new API
 * or a prior synthesis call), we skip. No mutable module flag, so behaviour
 * is correct under test reset / hot reload.
 */
function ensurePluginsGroup(): void {
  const exists = menuRegistry
    .snapshot("primary.settings")
    .some((i) => i.id === "plugins-group");
  if (exists) return;
  menuRegistry.addBuiltin([
    {
      id: "plugins-group",
      location: "primary.settings",
      label: "Plugins",
      isGroup: true,
      order: 999,
    },
  ]);
}

export function installHostExternals(): void {
  const ns = window.AIARB ?? ((window as any).AIARB = {} as WindowNamespace);

  // Runtime-loaded plugin bundles (agent-kanban, flow-manager, …) read the
  // historical camel-case spelling `window.AIArb`. Keep it as an alias of
  // the very same namespace object so `host.React`, `registerRoutes`, `chat`
  // and `modules` are all reachable through either spelling.
  const legacy = (window as any).AIArb as WindowNamespace | undefined;
  if (legacy && legacy !== ns && legacy.modules && !ns.modules) {
    ns.modules = legacy.modules;
  }
  if ((window as any).AIArb !== ns) (window as any).AIArb = ns;

  if (!window.AIARB.host) {
    window.AIARB.host = {
      React,
      ReactDOM,
      get antd() {
        return getHostUiDependencies().antd;
      },
      get antdIcons() {
        return getHostUiDependencies().antdIcons;
      },
      get apiBaseUrl() {
        return getApiBaseUrl();
      },
      getApiUrl,
      getApiToken,
      prepareBrowserSession,
      usesBrowserSession,
    };
  }

  // ── Console-wide extension API ─────────────────────────────────────────
  if (!window.AIARB.menu) window.AIARB.menu = buildMenuNamespace();
  if (!window.AIARB.route) window.AIARB.route = buildRouteNamespace();
  if (!window.AIARB.slot) window.AIARB.slot = buildSlotNamespace();
  if (!window.AIARB.audit) window.AIARB.audit = buildAuditNamespace();
  if (!window.AIARB.paw) window.AIARB.paw = pawSdkFactory;
  if (!window.AIARB.memoryBackends) {
    window.AIARB.memoryBackends = memoryBackendNamespace;
  }
  if (!window.AIARB.settingsSearch) {
    window.AIARB.settingsSearch = settingsSearchNamespace;
  }

  // ── Back-compat shim ───────────────────────────────────────────────────
  // Legacy registerRoutes(pluginId, routes[]) fans out to:
  //   1. route.add with id = `legacy:<pluginId>:<path>`
  //   2. menu.add under the synthesized `plugins-group` (settings location).
  // Visual output matches the pre-refactor Sidebar plugins-group rendering.
  //
  // EXCEPTION: PawApp routes (path starting with `/apps/`) register the
  // route only — NO sidebar menu entry. PawApps are reachable exclusively
  // through the App Center, which renders them inline via routeRegistry.
  if (!window.AIARB.registerRoutes) {
    window.AIARB.registerRoutes = (pluginId, routes) => {
      for (const r of routes) {
        const id = `legacy:${pluginId}:${r.path.replace(/^\//, "")}`;
        routeRegistry.add(pluginId, {
          id,
          path: r.path,
          component: r.component,
          meta:
            r.title === undefined
              ? undefined
              : {
                  domain: "extensions",
                  title: r.title,
                  scope: "global",
                  layout: "standard",
                  navigation: "settings",
                },
        });

        // PawApp pages are surfaced only in the App Center — never as a
        // standalone sidebar menu item.
        if (/^\/apps\//.test(r.path)) continue;

        ensurePluginsGroup();
        const label = r.label;
        menuRegistry.add(pluginId, {
          id,
          location: "primary.settings",
          parentId: "plugins-group",
          label:
            typeof label === "function"
              ? () => label(i18n.resolvedLanguage ?? i18n.language ?? "en")
              : label,
          // Emoji string in original API → wrap to match prior Sidebar font-size styling.
          icon: React.createElement(
            "span",
            { style: { fontSize: 16 } },
            r.icon,
          ),
          route: id,
          order: r.priority ?? 0,
        });
      }
      // Keep the legacy pluginSystem in sync so usePlugins().pluginRoutes still works
      // for any consumer that has not migrated yet (e.g. the chat-extension branch).
      pluginSystem.addRoutes(pluginId, routes);
      console.info(
        `[plugin:${pluginId}] registerRoutes → ${routes.length} route(s) (translated to menu+route)`,
      );
    };
  }

  if (!window.AIARB.registerToolRender) {
    window.AIARB.registerToolRender = (pluginId, renderers) => {
      pluginSystem.addToolRenderers(pluginId, renderers);
      console.info(
        `[plugin:${pluginId}] registerToolRender → ${Object.keys(
          renderers,
        ).join(", ")}`,
      );
    };
  }
}
