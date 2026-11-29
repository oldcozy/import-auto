"use client";

import { useEffect, useState } from "react";
import { api } from "../../lib/api";

/** 관리자(아들)인지. 관리자에게만 보일 것(묶음번호, 항구, 직접 올리기 등)을 가린다. 모르면 false. */
export function useIsAdmin(): boolean {
  const [admin, setAdmin] = useState(false);
  useEffect(() => {
    api.me().then((u) => setAdmin(u.is_admin), () => setAdmin(false));
  }, []);
  return admin;
}
