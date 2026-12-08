import { Bar, BarChart, CartesianGrid, Cell, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

type ActivityPoint = { date: string; investigations: number };
type DecisionPoint = { decision: string; count: number };

export function ActivityChart({ data }: { data: ActivityPoint[] }) {
  return <div className="live-chart" aria-label="Investigations created in the last seven days"><ResponsiveContainer width="100%" height={220}><BarChart data={data} margin={{ top: 10, right: 5, left: -18, bottom: 0 }}><CartesianGrid stroke="rgba(130,157,190,.1)" vertical={false} /><XAxis dataKey="date" tickFormatter={(value: string) => new Date(`${value}T00:00:00`).toLocaleDateString(undefined, { weekday: "short" })} tick={{ fill: "#8290a7", fontSize: 9 }} axisLine={false} tickLine={false} /><YAxis allowDecimals={false} tick={{ fill: "#8290a7", fontSize: 9 }} axisLine={false} tickLine={false} /><Tooltip cursor={{ fill: "rgba(83,160,225,.08)" }} contentStyle={{ border: "1px solid rgba(137,161,197,.2)", borderRadius: 6, background: "#111b2d", color: "#e7edf7", fontSize: 10 }} labelFormatter={(value) => new Date(`${value}T00:00:00`).toLocaleDateString()} /><Bar dataKey="investigations" name="Investigations" fill="#4da7ef" radius={[4, 4, 0, 0]} maxBarSize={34} /></BarChart></ResponsiveContainer></div>;
}

export function DecisionChart({ data }: { data: DecisionPoint[] }) {
  const colors = ["#55bd97", "#dcae5c", "#d9797f", "#5ea9e9", "#9a83df"];
  return <div className="decision-chart-wrap"><div className="decision-pie"><ResponsiveContainer width="100%" height="100%"><PieChart><Pie data={data} dataKey="count" nameKey="decision" innerRadius={52} outerRadius={74} paddingAngle={2} stroke="none">{data.map((item, index) => <Cell key={item.decision} fill={colors[index % colors.length]} />)}</Pie><Tooltip contentStyle={{ border: "1px solid rgba(137,161,197,.2)", borderRadius: 6, background: "#111b2d", color: "#e7edf7", fontSize: 10 }} /></PieChart></ResponsiveContainer><span className="pie-total">{data.reduce((sum, item) => sum + item.count, 0)}<small>decisions</small></span></div><div className="decision-breakdown">{data.map((item, index) => <div className="decision-row" key={item.decision}><span className="decision-dot" style={{ background: colors[index % colors.length] }} /><span>{item.decision.replaceAll("_", " ")}</span><strong>{item.count}</strong></div>)}</div></div>;
}
