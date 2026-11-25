"use client";

/* D648: what the person answered to 小Pai's questions, as the server recorded it (run.answers).
   A clicked option used to leave no trace in the thread; it now stays as the person's own message,
   with the question it answers. The server gives the clicked option's label or the typed text. */
import { PaiMessage } from "./pai-conversation";
import styles from "./pai-conversation.module.css";

export type RunAnswer = { question_sequence: number; answered_at: string; items: { question_id: string; question: string; answer: string }[] };

export function PaiAnswers({ answers }: { answers?: RunAnswer[] | null }) {
  return <>{(Array.isArray(answers) ? answers : []).filter(set => set.items?.length).map(set =>
    <PaiMessage key={set.question_sequence} from="user" label="你对小Pai 提问的答复">
      <dl className="space-y-1.5 text-sm" data-run-answers={set.question_sequence}>{set.items.map(item => <div key={item.question_id} className="min-w-0">
        {item.question && <dt className={styles.steerNote}>{item.question}</dt>}
        <dd className="m-0 whitespace-pre-wrap break-words">{item.answer}</dd>
      </div>)}</dl>
      <p className={styles.steerNote}>答复小Pai 的提问 · <time dateTime={set.answered_at}>{new Date(set.answered_at).toLocaleString("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" })}</time></p>
    </PaiMessage>)}</>;
}
