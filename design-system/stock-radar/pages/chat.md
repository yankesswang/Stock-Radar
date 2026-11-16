# Radar AI Chat Override

Applies to the floating Radar AI launcher, conversation panel, history, context controls, messages, and composer.

## Information architecture

- The dock has three mutually exclusive views: Conversation, History, and Data Sources.
- Opening History or Data Sources replaces the conversation body instead of compressing it.
- The header exposes at most three primary actions at once: New Chat, History, and Close.
- Advanced context controls live behind a clearly labelled “Manage data sources” action.

## Conversation

- User questions use a compact tinted bubble; long AI answers use a full-width neutral reading surface.
- The empty state explains scope in one sentence, then prioritizes recent conversations and up to four suggestions.
- Streaming exposes a status announcement and a visible stop control.
- Errors appear beside the conversation with a one-click retry action.

## Composer

- Keep the composer fixed at the bottom of the panel.
- The textarea grows from one to five lines and has a visible 2,000-character limit.
- Enter submits; Shift+Enter inserts a newline. Display this behavior below the field.
- Send/stop is always a minimum 44×44px touch target with a descriptive accessible name.

## Responsive behavior

- Mobile uses a full-height panel with safe-area padding and contained scrolling.
- Desktop uses a 460px reading width by default and remains movable/resizable.
- The launcher stays in the conventional bottom-right position and never covers central chart data.

## Accessibility

- The panel is a labelled non-modal dialog because users may continue referencing the page behind it.
- Escape first returns from History/Data Sources to Conversation, then closes the panel.
- Closing restores focus to the launcher.
- Icon buttons have explicit labels; conversation status uses a polite live region without announcing every streamed token.
