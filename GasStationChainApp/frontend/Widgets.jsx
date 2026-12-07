export function Panel({title, children}) {
  return <section className="panel"><h2>{title}</h2>{children}</section>;
}

export function Card({label, value, foot, positive = false}) {
  return (
    <article className="kpi">
      <h2>{label}</h2><strong className={positive ? "positive" : undefined}>{value}</strong>
      <p className="quiet">{foot}</p>
    </article>
  );
}

export function Table({headings, rows, rowKeys, sortColumn = -1, sortDirection}) {
  return (
    <div className="table-scroll" tabIndex={0} role="region" aria-label="Таблица данных">
      <table>
        <thead><tr>{headings.map((heading, i) =>
          <th key={i} scope="col" aria-sort={sortColumn === i ? sortDirection : undefined}>{heading}</th>)}</tr></thead>
        <tbody>{rows.map((row, i) => <tr key={rowKeys?.[i] ?? i}>
          {row.map((cell, j) => <td key={j}>{cell}</td>)}
        </tr>)}</tbody>
      </table>
    </div>
  );
}
