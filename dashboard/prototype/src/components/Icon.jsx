// Icons: Google's Material Symbols, Rounded, weight 400 (@material-symbols/svg-400, Apache-2.0), drawn inline so they
// take currentColor. Only the names in the glob are bundled: add a name there before using it.

const FILES = import.meta.glob(
  '/node_modules/@material-symbols/svg-400/rounded/{bedtime,check_circle,chevron_right,content_copy,contrast,dark_mode,delete,error,flag,hard_drive,history,home,hourglass,info,inventory_2,keyboard_arrow_down,language,layers,light_mode,monitoring,open_in_new,person_off,rule,schedule,shield,trending_flat,trending_up,warning}.svg',
  { query: '?raw', import: 'default', eager: true },
);

// Every file is a single path: keep its viewBox and path data.
const shape = (svg) => ({ viewBox: svg.match(/viewBox="([^"]+)"/)[1], d: svg.match(/ d="([^"]+)"/)[1] });
const SHAPES = Object.fromEntries(Object.entries(FILES).map(([file, svg]) => [file.match(/(\w+)\.svg$/)[1], shape(svg)]));

export function Icon({ name, size = 'sm', label, className = '' }) {
  const { viewBox, d } = SHAPES[name];
  return (
    <svg className={`icon icon-${size} ${className}`} viewBox={viewBox} role={label ? 'img' : undefined}
      aria-label={label} aria-hidden={label ? undefined : true}>
      <path d={d} />
    </svg>
  );
}
