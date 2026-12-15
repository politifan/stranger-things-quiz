"use strict";

const dialog = byId("account");
const accountError = byId("account-error");
const resultAccount = byId("result-account");
const saveStatus = byId("save-status");
let pendingSave;

async function api(path, body) {
    const response = await fetch(path, body === undefined ? { cache: "no-store" } : {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Ошибка запроса.");
    return data;
}

function showError(error) {
    accountError.textContent = error instanceof TypeError ? "Нет связи с сервером. Попробуй ещё раз." : error.message;
}

dialog.querySelector(".dismiss").onclick = () => dialog.close();

if (!user) {
    let registering;
    const submit = byId("account-submit");
    const toggle = byId("switch-mode");
    function openForm(register) {
        registering = register;
        accountError.textContent = "";
        byId("account-title").textContent = register ? "Регистрация" : "Вход";
        submit.textContent = register ? "Зарегистрироваться" : "Войти";
        toggle.textContent = register ? "Уже есть профиль? Войти" : "Зарегистрироваться";
        dialog.showModal();
        byId("nickname").focus();
    }
    byId("login").onclick = resultAccount.onclick = () => openForm(false);
    byId("register").onclick = () => openForm(true);
    toggle.onclick = () => openForm(!registering);
    byId("account-form").onsubmit = async event => {
        event.preventDefault();
        submit.disabled = true;
        accountError.textContent = "";
        try {
            const name = byId("nickname").value;
            const account = await api(registering ? "/api/register" : "/api/login", { name });
            // Claim a guest run just once, without replacing progress on an empty login.
            if (answers.length && save(quizKey(account))) {
                sessionStorage.removeItem(storageKey);
            } else if (finished) {
                // Storage can be disabled. Save the portrait before leaving this page.
                const [winner, runner_up] = rankProfiles();
                await api("/api/results", { winner, runner_up, attempt, user_id: account.id });
            }
            history.replaceState(null, "", "#my-profile");
            location.reload();
        } catch (error) {
            showError(error);
            submit.disabled = false;
        }
    };
} else {
    function historyEntry({ winner, runner_up, created_at }) {
        const [name, headline, , , , trait, accent, initials] = profiles[winner];
        const item = element("li", "", "history-entry");
        item.style.setProperty("--accent", accent);
        const date = element("time", new Date(created_at).toLocaleString("ru-RU", {
            dateStyle: "long", timeStyle: "short",
        }));
        date.dateTime = created_at;
        const mark = element("span", initials, "monogram");
        mark.setAttribute("aria-hidden", "true");
        const body = element("div", "");
        body.append(date, element("h4", name), element("p", `${trait} · ${headline}`),
            element("p", `Второе совпадение — ${profiles[runner_up][0]}`));
        item.append(mark, body);
        return item;
    }

    async function openProfile() {
        const list = byId("history");
        byId("to-quiz").textContent = finished ? "Пройти заново" : "К тесту";
        accountError.textContent = "";
        list.textContent = "Загружаем результаты…";
        dialog.showModal();
        try {
            await pendingSave;
            const profile = await api("/api/profile");
            if (profile.id !== user.id) throw new Error("Профиль изменился. Обнови страницу.");
            list.replaceChildren(...profile.results.map(historyEntry));
            if (!profile.results.length) list.textContent = "Пройди тест, и здесь появится твой первый результат.";
        } catch (error) {
            list.replaceChildren();
            showError(error);
        }
    }

    result.addEventListener("portrait", ({ detail }) => {
        const run = attempt;
        resultAccount.textContent = "Мой профиль";
        resultAccount.onclick = openProfile;
        if (recorded) {
            saveStatus.textContent = "Результат сохранён.";
            return;
        }
        saveStatus.textContent = "Сохраняем результат…";
        pendingSave = api("/api/results", { ...detail, attempt: run, user_id: user.id }).then(() => {
            if (attempt !== run) return;
            recorded = true;
            save();
            saveStatus.textContent = "Результат сохранён.";
        }).catch(error => {
            if (attempt !== run) return;
            saveStatus.textContent = error instanceof TypeError ? "Не удалось сохранить результат." : error.message;
            resultAccount.textContent = "Повторить";
            resultAccount.onclick = () => renderResult(false);
        });
    });

    byId("open-profile").onclick = openProfile;
    byId("to-quiz").onclick = () => {
        dialog.close();
        if (finished) byId("restart").click();
        byId("quiz").scrollIntoView();
    };
    byId("logout").onclick = async () => {
        try {
            await api("/api/logout", {});
            location.reload();
        } catch (error) {
            showError(error);
        }
    };
    if (location.hash === "#my-profile") {
        history.replaceState(null, "", location.pathname + location.search);
        document.addEventListener("DOMContentLoaded", openProfile);
    }
}
