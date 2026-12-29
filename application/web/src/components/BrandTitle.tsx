import logoDark from "../assets/agent-skills-dark.svg";
import logoLight from "../assets/agent-skills-light.svg";

/** Wordmark logo. CSS shows only the variant matching the current theme. */
export function BrandTitle({ title }: { title: string }) {
  return (
    <>
      <img
        className="brand-logo brand-logo-dark"
        src={logoDark}
        alt={title}
        draggable={false}
      />
      <img
        className="brand-logo brand-logo-light"
        src={logoLight}
        alt={title}
        draggable={false}
      />
    </>
  );
}
