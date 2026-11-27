import Link from "next/link";

export default function Home() {
  return (
    <main>
      <h1>무엇을 할까요?</h1>
      <div className="stack">
        <Link href="/orders" className="card link-card">
          <strong>구매 목록</strong>
          <span className="card-sub">핀둬둬에서 산 주문을 적고 봐요.</span>
        </Link>
        <Link href="/bundles" className="card link-card">
          <strong>묶음·신청</strong>
          <span className="card-sub">주문을 묶어서 에이셉 신청 엑셀을 받아요.</span>
        </Link>
      </div>
    </main>
  );
}
