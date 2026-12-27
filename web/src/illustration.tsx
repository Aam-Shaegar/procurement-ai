export function Shipment() {
  return (
    <svg
      className="shipment"
      viewBox="0 0 480 248"
      fill="none"
      aria-hidden="true"
    >
      <defs>
        <linearGradient id="tape" x1="0" x2="1" y1="0" y2="0">
          <stop stopColor="#fce4a2" />
          <stop offset="1" stopColor="#f5bb60" />
        </linearGradient>
        <linearGradient id="manifest" x1="0" y1="0" x2=".8" y2="1">
          <stop stopColor="#fafff8" />
          <stop offset="1" stopColor="#b5ecda" />
        </linearGradient>
        <g
          id="parcel"
          stroke="#1b5b4b"
          strokeWidth="1.6"
          strokeLinejoin="round"
        >
          <path d="M0 25 48 0l48 25-48 25Z" fill="#dcfae8" />
          <path d="M0 25v54l48 25V50Z" fill="#ace5c8" />
          <path d="M48 50v54l48-25V25Z" fill="#70c69f" />
          <path
            d="M19 15 29 10l48 25v18l-5-1-5 6V40Z"
            fill="url(#tape)"
            strokeWidth="1"
          />
          <path d="M8 53v16l20 10V63Z" fill="#f3fff2" stroke="none" />
          <path
            d="M12 59l12 6m-12-2 7 3.5"
            strokeWidth="2"
            strokeLinecap="round"
          />
          <path
            d="M65 87v-8m5 5.5V75m4 7.5v-6m4 4v-8m6 5v-9m4 6v-8"
            strokeWidth="1.8"
          />
        </g>
      </defs>
      <g stroke="#8bdabe" strokeWidth="1.15">
        <path
          d="m6 177 129 67 173-90-129-67ZM6 145l179 93 141-73M23 119l201 105M2 199l114-59"
          opacity=".3"
        />
        <path
          d="M17 81h39c35 0 16-52 57-52h86c34 0 25 37 59 37h43M207 211c37 0 36-32 81-32h165"
          strokeDasharray="4 7"
          strokeLinecap="round"
        />
        <circle cx="17" cy="81" r="5" fill="#9ae7c8" />
        <circle cx="453" cy="179" r="5" fill="#9ae7c8" />
        <path d="M59 19v14m-7-7h14m170 79v10m-5-5h10M415 38v14m-7-7h14M29 211v14m-7-7h14" />
      </g>
      <path d="M22 179 131 235 241 178 132 122Z" fill="#051d1a" opacity=".36" />
      <use href="#parcel" x="30" y="95" />
      <use href="#parcel" x="132" y="95" />
      <use href="#parcel" x="81" y="122" />
      <use href="#parcel" x="81" y="40" />
      <g transform="translate(287,25) rotate(8 65 88)">
        <rect x="7" y="9" width="125" height="166" rx="12" fill="#0b302b" />
        <rect
          x="-10"
          y="4"
          width="125"
          height="166"
          rx="12"
          fill="#47ac8a"
          stroke="#82e2b9"
          transform="rotate(-16 50 146)"
        />
        <rect
          width="125"
          height="166"
          rx="12"
          fill="url(#manifest)"
          stroke="#194d43"
          strokeWidth="2"
        />
        <g strokeLinecap="round" strokeLinejoin="round">
          <path d="M21 25h43" stroke="#1e6655" strokeWidth="5" />
          <path d="M21 36h76" stroke="#7abca7" strokeWidth="3" />
          <path d="M21 50h84m-84 75h84" stroke="#8bc6b1" />
          {[66, 88, 110].map((y, i) => (
            <g key={y} transform={"translate(20," + y + ")"}>
              <path d="m0 0 4 4 7-9" stroke="#137259" strokeWidth="3" />
              <path
                d={"M22 0h" + [30, 22, 32][i]}
                stroke="#6aa88e"
                strokeWidth="4"
              />
              <path d="M70 0h12" stroke="#276e5d" strokeWidth="4" />
            </g>
          ))}
          <path d="M22 144h19m19 0h42" stroke="#28725d" strokeWidth="4" />
        </g>
      </g>
      <circle cx="407" cy="173" r="31" fill="#124238" />
      <circle
        cx="407"
        cy="171"
        r="27"
        fill="#efc775"
        stroke="#ffe7a7"
        strokeWidth="2"
      />
      <path
        d="m394 171 9 9 17-19"
        stroke="#18493b"
        strokeWidth="5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}
