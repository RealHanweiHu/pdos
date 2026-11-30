import type { Metadata } from "next";
import { RegisterPage } from "@/features/account/register-page";

export const metadata: Metadata = { title: "注册 · PDOS", referrer: "no-referrer" };
export default function Page() {
  return <RegisterPage/>;
}
