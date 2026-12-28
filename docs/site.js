"use strict";

const cards = Array.from(document.querySelectorAll(".task-card"));
const groupButtons = Array.from(document.querySelectorAll(".group-filter"));
const search = document.querySelector("#search");
const domain = document.querySelector("#domain");
const difficulty = document.querySelector("#difficulty");
let group = "all";
const scopeButtons = Array.from(document.querySelectorAll(".scope-filter"));
const fullGalleryEnabled = scopeButtons.some(button => button.dataset.scope === "all");
let scope = fullGalleryEnabled && new URLSearchParams(location.search).get("scope") === "all"
  ? "all" : "paper";

function inScope(card) {
  return scope === "all" || card.dataset.paper === "true";
}

function updateScope() {
  for (const button of scopeButtons) {
    button.setAttribute("aria-pressed", String(button.dataset.scope === scope));
  }
  for (const card of cards) {
    const link = card.querySelector("[data-task-link]");
    const url = new URL(link.href);
    if (scope === "all") url.searchParams.set("scope", "all");
    else url.searchParams.delete("scope");
    link.href = url.href;
  }
  filterTasks();
}

for (const button of scopeButtons) {
  button.addEventListener("click", () => {
    scope = button.dataset.scope;
    const url = new URL(location.href);
    if (scope === "all") url.searchParams.set("scope", "all");
    else url.searchParams.delete("scope");
    history.replaceState(null, "", url);
    updateScope();
  });
}

function filterTasks() {
  const query = search.value.trim().toLowerCase();
  let visible = 0;
  for (const card of cards) {
    const matches = inScope(card) && (group === "all" || card.dataset.group === group)
      && (domain.value === "all" || card.dataset.domain === domain.value)
      && (difficulty.value === "all" || card.dataset.difficulty === difficulty.value)
      && card.dataset.search.includes(query);
    card.hidden = !matches;
    if (matches) visible++;
  }
  document.querySelector("#empty").hidden = visible !== 0;
}

for (const button of groupButtons) {
  button.addEventListener("click", () => {
    group = button.dataset.group;
    for (const choice of groupButtons) {
      choice.setAttribute("aria-pressed", String(choice === button));
    }
    filterTasks();
  });
}

search.addEventListener("input", filterTasks);
domain.addEventListener("change", filterTasks);
difficulty.addEventListener("change", filterTasks);
updateScope();

const table = document.querySelector("#results-table");
const sortButtons = Array.from(table.querySelectorAll("button[data-column]"));
for (const button of sortButtons) {
  button.addEventListener("click", () => {
    const column = Number(button.dataset.column);
    const header = button.closest("th");
    const prior = header.getAttribute("aria-sort");
    const ascending = prior === "descending" || (prior === "none" && column === 0);
    const direction = ascending ? 1 : -1;
    const rows = Array.from(table.tBodies[0].rows);
    rows.sort((a, b) => {
      const first = a.cells[column].dataset;
      const second = b.cells[column].dataset;
      if (first.sort === "" && second.sort === "") return 0;
      if (first.sort === "") return 1;
      if (second.sort === "") return -1;
      if (column === 0) return direction * first.sort.localeCompare(second.sort);
      const primary = Number(first.sort) - Number(second.sort);
      const secondary = Number(first.sortSecondary || 0) - Number(second.sortSecondary || 0);
      return direction * (primary || secondary);
    });
    table.tBodies[0].append(...rows);
    for (const control of sortButtons) {
      control.closest("th").setAttribute("aria-sort", "none");
      control.querySelector(".sort-indicator").textContent = "↕";
    }
    header.setAttribute("aria-sort", ascending ? "ascending" : "descending");
    button.querySelector(".sort-indicator").textContent = ascending ? "↑" : "↓";
  });
}
