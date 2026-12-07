import {useCallback, useEffect, useState} from "react";
import {createRoot} from "react-dom/client";
import {api, errorMessage} from "./api.js";
import {Dashboard} from "./Dashboard.jsx";
import "./styles.css";

const pages = [
  ["forecast", "Прогноз"], ["quality", "Точность"], ["factors", "Факторы и сценарии"],
];

function Header({user, page, onPage, onLogout, logoutMessage}) {
  return (
    <header>
      <div className="wrap header">
        <div><h1>Продажи сети АЗС</h1><p className="quiet">Прогноз и сопоставление с историей</p></div>
        {user && <div id="identity" className="identity">
          <span id="session-label" className="release">{user.mock ? "Демо · синтетические данные" : user.email}</span>
          <button id="logout" type="button" hidden={user.mock} onClick={onLogout}>Выйти</button>
          {logoutMessage && <p className="form-status" role="status">{logoutMessage}</p>}
        </div>}
      </div>
      {user && <nav id="navigation" className="wrap tabs" aria-label="Разделы">
        {pages.map(([id, label]) => <button key={id} type="button" id={"nav-" + id} data-view={id}
          aria-current={page === id ? "page" : undefined} onClick={() => onPage(id)}>{label}</button>)}
      </nav>}
    </header>
  );
}

function Login({initialMessage, onLogin}) {
  const [register, setRegister] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState(initialMessage || "");

  async function submit(event) {
    event.preventDefault();
    if (busy) return;
    const form = event.currentTarget;
    const values = new FormData(form);
    setBusy(true);
    setMessage("Отправляем запрос…");
    try {
      const result = await api("/auth/" + (register ? "register" : "login"), {method: "POST",
        data: {email: values.get("email"), password: values.get("password")}});
      form.elements.namedItem("password").value = "";
      if (register) {
        setRegister(false);
        setMessage(result.message);
      } else {
        onLogin(await api("/auth/session"));
      }
    } catch (error) {
      setMessage(errorMessage(error));
      if (error.field === "email" || error.field === "password") form.elements.namedItem(error.field)?.focus();
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel login" id="login">
      <h2 id="login-title">{register ? "Создание учётной записи" : "Вход в пульт продаж"}</h2>
      <p id="auth-note" className="quiet">Войдите, чтобы открыть доступные вам АЗС и сохранённые срезы.</p>
      <form id="auth-form" onSubmit={submit}>
        <label>Электронная почта<input id="email" name="email" type="email" autoComplete="username" required maxLength={255} /></label>
        <label>Пароль<input id="password" name="password" type="password" autoComplete={register ? "new-password" : "current-password"}
          minLength={12} maxLength={128} required /></label>
        <p id="auth-status" className="form-status" role="status">{message}</p>
        <div className="actions">
          <button type="submit" id="auth-submit" className="primary" disabled={busy}>{register ? "Зарегистрироваться" : "Войти"}</button>
          <button type="button" id="auth-toggle" disabled={busy} onClick={() => {
            setRegister(!register);
            setMessage("");
          }}>{register ? "Ко входу" : "Создать учётную запись"}</button>
        </div>
      </form>
    </section>
  );
}

function App() {
  const [session, setSession] = useState({loading: true, user: null, message: ""});
  const [page, setPage] = useState("forecast");
  const [logoutMessage, setLogoutMessage] = useState("");
  const user = session.user;

  const openSession = useCallback(account => {
    setSession({loading: false, user: account, message: ""});
    setLogoutMessage("");
  }, []);

  const closeSession = useCallback((message = "") => {
    setSession({loading: false, user: null, message});
    setPage("forecast");
  }, []);
  const expire = useCallback(() => closeSession("Сессия завершилась. Войдите ещё раз."), [closeSession]);

  useEffect(() => {
    const request = new AbortController();
    api("/auth/session", {signal: request.signal}).then(account => {
      if (!request.signal.aborted) openSession(account);
    }).catch(error => {
      if (!request.signal.aborted) closeSession(error.status === 401 ? "" : errorMessage(error));
    });
    return () => request.abort();
  }, [openSession, closeSession]);

  async function logout() {
    try {
      await api("/auth/logout", {method: "POST"});
      closeSession();
    } catch (error) {
      if (error.status === 401) expire(); else setLogoutMessage(errorMessage(error));
    }
  }

  return (
    <>
      <Header user={user} page={page} onPage={setPage} onLogout={logout} logoutMessage={logoutMessage} />
      <main className="wrap">
        {session.loading ? <p id="initial-status" className="notice" role="status">Проверяем подключение…</p> :
          user ? <Dashboard page={page} onPage={setPage} onExpire={expire} /> :
            <Login initialMessage={session.message} onLogin={openSession} />}
      </main>
    </>
  );
}

createRoot(document.getElementById("root")).render(<App />);
