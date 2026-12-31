// places.svelte.ts — the projects and profiles this window can move to. Each
// project of a profile has its own running Aura; the engine starts or finds it
// and answers with a one-time address, and this same window goes there.

import { fetchApi } from "./api";
import { saveView } from "./view.svelte";

export type Project = { id: string; name: string; folder: string; missing: boolean; here: boolean;
  used?: number; branch?: string; counts?: { chats: number; todo: number; memory: number } };
export type Profile = { name: string; here: boolean; models: number; projects: number; can_delete: boolean };

export const places = $state({
  projects: [] as Project[], profiles: [] as Profile[], profile: "",
  opening: "",                 // what is being opened, for the "Opening …" line
  fault: "",
});

async function call(path: string, body?: object): Promise<any> {
  try {
    const r = await fetchApi(`/api/v1/${path}`, {
      method: body ? "POST" : "GET",
      headers: { "X-Aura-App": "1", ...(body ? { "Content-Type": "application/json" } : {}) },
      ...(body ? { body: JSON.stringify(body) } : {}),
    });
    return (await r.json().catch(() => null)) ?? { ok: false, error: `request failed (${r.status})` };
  } catch {
    return { ok: false, error: "Aura didn't answer. Try again." };
  }
}

export async function loadProjects() {
  const d = await call("projects");
  if (Array.isArray(d?.projects)) places.projects = d.projects;
}
export async function loadProfiles() {
  const d = await call("profiles");
  if (Array.isArray(d?.profiles)) { places.profiles = d.profiles; places.profile = d.current; }
}

export const goTo = { url: (url: string) => { window.location.href = url; } };

async function move(label: string, path: string, body: object, hash: string): Promise<boolean> {
  if (places.opening) return false;
  places.opening = label;
  places.fault = "";
  await saveView();                  // open chats and unsent words wait here
  const d = await call(path, body);
  if (d?.url) {
    goTo.url(d.url + hash);          // "opening" stays on until the page is gone
    return true;
  }
  places.opening = "";
  if (d?.here) { window.location.hash = hash; return true; }
  if (!d?.cancelled) places.fault = d?.error || "it could not be opened";
  return false;
}

export function openProject(p: { id: string; name: string }, hash = "#/chats") {
  return move(p.name, "projects/open", { id: p.id }, hash);
}
export function openFolder() {
  return move("the folder", "projects/open", {}, "#/chats");
}
/** The project's folder was moved: pick where it is now; its chats follow. */
export async function moveProject(id: string) {
  places.fault = "";
  const d = await call("projects/move", { id });
  if (d?.ok) await loadProjects();
  else if (!d?.cancelled) places.fault = d?.error || "the project was not moved";
  return !!d?.ok;
}
export async function forgetProject(id: string) {
  places.fault = "";
  const d = await call("projects/forget", { id });
  if (d?.ok) await loadProjects();
  else places.fault = d?.error || "the project was not removed";
  return !!d?.ok;
}
export function openProfile(name: string) {
  return move(name, "profiles/open", { name }, "#/chats");
}
export async function createProfile(name: string, copyModels: boolean): Promise<{ name: string; fault: string }> {
  const d = await call("profiles", { name, copy_models: copyModels });
  if (d?.ok) await loadProfiles();
  return { name: d?.name || name, fault: d?.ok ? "" : d?.error || "the profile was not made" };
}
export async function deleteProfile(name: string): Promise<string> {
  const d = await call("profiles/delete", { name });
  if (d?.ok) await loadProfiles();
  return d?.ok ? "" : d?.error || "the profile was not deleted";
}
