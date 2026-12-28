"use strict";

const navigation = Array.from(document.querySelectorAll("[data-nav-scope]"));
const hasPaperNavigation = navigation.some(nav => nav.dataset.navScope === "paper");
const hasAllNavigation = navigation.some(nav => nav.dataset.navScope === "all");
const scope = hasAllNavigation && (new URLSearchParams(location.search).get("scope") === "all" || !hasPaperNavigation)
  ? "all" : "paper";
for (const nav of navigation) {
  nav.hidden = nav.dataset.navScope !== scope;
}
