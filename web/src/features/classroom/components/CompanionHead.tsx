interface CompanionHeadProps {
  sectionTitle: string | null;
}

/** Companion sidebar header: pet avatar and current section title. */
export function CompanionHead({ sectionTitle }: CompanionHeadProps) {
  return (
    <div className="companion-head">
      <div className="pet-avatar">
        <img src="/pet/xiaoye_listen.png" alt="小页正在听你上课" />
      </div>
      <div className="companion-title">
        <b>小页 · 陪你学这一节</b>
        <small>
          <i aria-hidden="true" />
          {sectionTitle || "正在准备陪你学"}
        </small>
      </div>
    </div>
  );
}
