import { useQuery } from "../hooks";
import type { Channel } from "../types";
import type { ConversationDetail, Mention } from "../conversations/types";

export function useVisionAvailability(
  conversation: ConversationDetail,
  recipients: string[],
  mentions: Mention[],
  enabled: boolean,
): "supported" | "unsupported" | "unknown" {
  const channels = useQuery<Channel[]>(enabled ? "/channels" : null);
  const selected = recipients.length
    ? conversation.members.filter((member) => recipients.includes(member.id))
    : mentions.length
      ? conversation.members.filter((member) =>
          mentions.some((mention) => mention.agent_id === member.agent_id),
        )
      : conversation.kind === "private"
        ? conversation.members
        : [];
  if (!selected.length || !channels.data) return "unknown";
  const values = selected.map((member) => {
    const channel = channels.data?.find(
      (item) => item.id === (member.channel_id || member.model.channel_id),
    );
    const model = member.model.model || channel?.config.default_model;
    const profile = channel?.config.model_profiles?.find(
      (item) => item.model === model,
    );
    if (profile?.vision === false) return false;
    return profile?.vision === true &&
      channel?.config.adapter_id === "native-media" &&
      channel.config.adapter_version === "3"
      ? true
      : undefined;
  });
  return values.some((value) => value === false)
    ? "unsupported"
    : values.every((value) => value === true)
      ? "supported"
      : "unknown";
}
