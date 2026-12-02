/** Logo do time (DATA TEAM). O arquivo fica em web/public; troque por um oficial com o mesmo nome. */
export function Logo({ size = 24 }: { size?: number }) {
  return <img className="logo-img" src="/logo-data-team.svg" width={size} height={size} alt="Data Team" />;
}
