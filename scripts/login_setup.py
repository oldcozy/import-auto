"""에이셉 로그인 정보를 이 PC에 등록하는 작은 창(이슈 #9). 서버 노트북에서 scripts\\server\\login_setup.cmd를 더블클릭한다.

- 저장은 Windows 자격 증명 관리자(scripts/credentials.py). 연결기가 도는 Windows 사용자로 열어야 연결기가 읽을 수 있다.
- 명령 인자·환경 변수·파일로는 받지 않는다. 저장된 비밀번호는 다시 보여 주지 않는다.
"""

import credentials

SERVICE = "asap"
SAVED = "저장돼 있어요"
NOT_SAVED = "아직 저장하지 않았어요"


def status_text() -> str:
    try:
        return SAVED if credentials.read(SERVICE) else NOT_SAVED
    except credentials.CredentialError as e:
        return str(e)


def save(username: str, password: str) -> tuple[bool, str]:
    """(저장했는지, 창에 보일 글). 아이디 앞뒤 빈칸은 떼고, 비밀번호는 적은 그대로 둔다."""
    try:
        credentials.write(SERVICE, username.strip(), password)
    except credentials.CredentialError as e:
        return False, str(e)
    return True, SAVED


def remove() -> str:
    try:
        credentials.delete(SERVICE)
    except credentials.CredentialError as e:
        return str(e)
    return NOT_SAVED


def main() -> None:
    import tkinter as tk
    from tkinter import messagebox

    window = tk.Tk()
    window.title("루다 - 에이셉 로그인 등록")
    window.resizable(False, False)
    frame = tk.Frame(window, padx=20, pady=16)
    frame.pack()
    status = tk.StringVar(value=status_text())
    tk.Label(frame, textvariable=status, wraplength=320).grid(row=0, column=0, columnspan=2, pady=(0, 12))
    tk.Label(frame, text="아이디").grid(row=1, column=0, sticky="w", padx=(0, 12))
    username = tk.Entry(frame, width=28)
    username.grid(row=1, column=1, pady=4)
    tk.Label(frame, text="비밀번호").grid(row=2, column=0, sticky="w", padx=(0, 12))
    password = tk.Entry(frame, width=28, show="●")
    password.grid(row=2, column=1, pady=4)

    def on_save() -> None:
        saved, text = save(username.get(), password.get())
        status.set(text)
        if saved:
            username.delete(0, tk.END)
            password.delete(0, tk.END)

    def on_remove() -> None:
        if messagebox.askyesno("지우기", "저장된 에이셉 로그인 정보를 지울까요?", parent=window):
            status.set(remove())

    buttons = tk.Frame(frame)
    buttons.grid(row=3, column=0, columnspan=2, pady=(12, 0))
    tk.Button(buttons, text="저장", width=10, command=on_save).pack(side="left", padx=4)
    tk.Button(buttons, text="지우기", width=10, command=on_remove).pack(side="left", padx=4)
    username.focus_set()
    window.mainloop()


if __name__ == "__main__":
    main()
