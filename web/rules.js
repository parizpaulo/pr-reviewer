const EMPTY_FORM = { title: "", severity: "BLOQUEIA", repos: [], paths: "", reference: "", body: "" };

function percent(value) {
  return value === null || value === undefined ? "—" : `${Math.round(value * 100)}%`;
}

export function createRules({ api, h, toast, renderSegmented }) {
  let data = null;
  let editing = null;
  let form = { ...EMPTY_FORM };
  let confirmDelete = null;

  const $ = (id) => document.getElementById(id);

  function scope(rule) {
    const repos = rule.repos.length ? rule.repos.join(", ") : "Todos os repos";
    return rule.paths.length ? `${repos}, em ${rule.paths.join(", ")}` : repos;
  }

  function usage(rule) {
    if (!rule.stats) return "Ainda não gerou comentário publicado.";
    const { posted, useful, precision } = rule.stats;
    return `${posted} comentário${posted === 1 ? "" : "s"} publicado${posted === 1 ? "" : "s"}, ${useful} corrigido${useful === 1 ? "" : "s"} ou acatado${useful === 1 ? "" : "s"}, acerto ${percent(precision)}.`;
  }

  function actions(rule) {
    if (rule.origin !== "interface") {
      return [h("span", { class: "rule-file mono" }, `review-rules/${rule.id}.md`)];
    }
    const deleting = confirmDelete === rule.id;
    return [
      h("button", { type: "button", class: "button button-small button-ghost", onclick: () => toggle(rule) }, rule.active ? "Desativar" : "Ativar"),
      h("button", { type: "button", class: "button button-small button-ghost", onclick: () => openForm(rule) }, "Editar"),
      h("button", { type: "button", class: `button button-small ${deleting ? "button-confirm-danger" : "button-ghost button-danger"}`, onclick: () => remove(rule) },
        deleting ? "Confirmar exclusão" : "Excluir"),
    ];
  }

  function renderList() {
    const list = $("rule-list");
    if (!data.rules.length) {
      list.replaceChildren(h("li", { class: "ranking-empty" }, "Nenhuma regra ainda. Crie uma com o que você reprovaria num review."));
      return;
    }
    list.replaceChildren(...data.rules.map((rule) => h("li", { class: "rule", "data-active": String(rule.active) },
      h("div", { class: "rule-head" },
        h("span", { class: "severity", "data-severity": rule.severity }, rule.severity),
        h("h2", { class: "rule-title" }, rule.title),
        rule.active ? null : h("span", { class: "rule-off" }, "Desativada")),
      h("p", { class: "rule-meta" }, h("span", {}, rule.origin === "arquivo" ? "Arquivo" : "Interface"), h("span", {}, scope(rule))),
      h("details", { class: "rule-body" }, h("summary", {}, "Ver texto da regra"), h("pre", {}, rule.body)),
      rule.reference ? h("p", { class: "rule-reference" }, "Referência: ",
        /^https?:\/\//.test(rule.reference) ? h("a", { href: rule.reference, target: "_blank", rel: "noreferrer" }, rule.reference) : rule.reference) : null,
      h("div", { class: "rule-foot" }, h("span", { class: "muted" }, usage(rule)), h("div", { class: "rule-actions" }, ...actions(rule))))));
  }

  function renderForm() {
    renderSegmented("rule-severity", data.severities.map((value) => ({ value, label: value })), form.severity, null,
      (value) => { form.severity = value; renderForm(); });
    $("rule-repos").replaceChildren(...data.repos.map((repo) => h("button", {
      type: "button", class: "chip toggle-chip mono", "aria-pressed": String(form.repos.includes(repo)),
      onclick: () => {
        form.repos = form.repos.includes(repo) ? form.repos.filter((item) => item !== repo) : [...form.repos, repo];
        renderForm();
      },
    }, repo)));
    $("rule-repos-hint").textContent = form.repos.length ? `Vale só para ${form.repos.join(", ")}.` : "Nenhum marcado: vale para todos os repos.";
  }

  function openForm(rule) {
    editing = rule ? rule.id : null;
    form = rule
      ? { title: rule.title, severity: rule.severity, repos: [...rule.repos], paths: rule.paths.join(", "), reference: rule.reference || "", body: rule.body }
      : { ...EMPTY_FORM };
    $("rule-title-input").value = form.title;
    $("rule-paths").value = form.paths;
    $("rule-reference").value = form.reference;
    $("rule-body").value = form.body;
    $("rule-form-title").textContent = rule ? "Editar regra" : "Nova regra";
    $("rule-drawer").showModal();
    renderForm();
    $("rule-title-input").focus();
  }

  function closeForm() {
    $("rule-drawer").close();
  }

  async function save(event) {
    event.preventDefault();
    const payload = {
      title: $("rule-title-input").value,
      severity: form.severity,
      repos: form.repos,
      paths: $("rule-paths").value.split(",").map((item) => item.trim()).filter(Boolean),
      reference: $("rule-reference").value,
      body: $("rule-body").value,
    };
    try {
      data = editing ? await api("PATCH", `/api/rules/${editing}`, payload) : await api("POST", "/api/rules", payload);
      toast(editing ? "Regra salva" : "Regra criada");
      closeForm();
      renderList();
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function toggle(rule) {
    try {
      data = await api("PATCH", `/api/rules/${rule.id}`, { active: !rule.active });
      toast(rule.active ? "Regra desativada" : "Regra ativada");
      renderList();
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function remove(rule) {
    if (confirmDelete !== rule.id) {
      confirmDelete = rule.id;
      renderList();
      return;
    }
    confirmDelete = null;
    try {
      data = await api("DELETE", `/api/rules/${rule.id}`);
      toast("Regra excluída");
      renderList();
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function load() {
    try {
      data = await api("GET", "/api/rules");
    } catch (error) {
      toast(error.message, "error");
      return;
    }
    renderList();
  }

  function start() {
    $("new-rule").addEventListener("click", () => openForm(null));
    $("cancel-rule").addEventListener("click", closeForm);
    $("close-rule").addEventListener("click", closeForm);
    $("rule-form").addEventListener("submit", save);
    $("rule-drawer").addEventListener("click", (event) => { if (event.target === $("rule-drawer")) closeForm(); });
    $("rule-drawer").addEventListener("close", () => { editing = null; });
  }

  return { start, loadRulesPage: load };
}
