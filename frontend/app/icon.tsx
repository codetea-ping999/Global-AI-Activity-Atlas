import { ImageResponse } from "next/og";

export const size = { width: 32, height: 32 };
export const contentType = "image/png";

export default function Icon() {
  return new ImageResponse(
    (
      <div
        style={{
          width: "100%",
          height: "100%",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          background: "#112827",
          borderRadius: 7,
        }}
      >
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            width: 20,
            height: 20,
            border: "2px solid #c7f3bb",
            borderRadius: 20,
          }}
        >
          <div
            style={{
              width: 5,
              height: 12,
              transform: "rotate(35deg)",
              background: "#c7f3bb",
            }}
          />
        </div>
      </div>
    ),
    size,
  );
}
