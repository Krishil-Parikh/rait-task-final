import sys
import time
import random

class AlchemyStyles:
    """The Styling Core for the Data Alchemist."""
    
    # ANSI ESCAPE COLORS
    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    
    # NEON HACKER COLORS
    MATRIX_GREEN = "\033[38;5;46m"
    NEON_CYAN = "\033[38;5;51m"
    LASER_RED = "\033[38;5;196m"
    GOLDEN_CODE = "\033[38;5;220m"
    DARK_VOID = "\033[38;5;235m"
    PURPLE_HAZE = "\033[38;5;129m"
    
    @staticmethod
    def glitch_print(text, delay=0.01):
        """Prints text with a slight 'typing' animation for that hacker vibe."""
        for char in text:
            sys.stdout.write(char)
            sys.stdout.flush()
            time.sleep(delay)
        print()

    @staticmethod
    def header(msg):
        print(f"\n{AlchemyStyles.BOLD}{AlchemyStyles.MATRIX_GREEN}┌────────────────────────────────────────────────────────────┐")
        print(f"│  {msg.upper():^56}  │")
        print(f"└────────────────────────────────────────────────────────────┘{AlchemyStyles.RESET}")

    @staticmethod
    def success(msg):
        print(f"{AlchemyStyles.MATRIX_GREEN}[SYSTEM] ✓ {msg}{AlchemyStyles.RESET}")

    @staticmethod
    def info(msg):
        print(f"{AlchemyStyles.NEON_CYAN}[LINK] ℹ {msg}{AlchemyStyles.RESET}")

    @staticmethod
    def warn(msg):
        print(f"{AlchemyStyles.GOLDEN_CODE}[WARN] ⚠ {msg}{AlchemyStyles.RESET}")

    @staticmethod
    def error(msg):
        print(f"{AlchemyStyles.LASER_RED}[CRITICAL] ✗ {msg}{AlchemyStyles.RESET}")

    @staticmethod
    def alchemy_log(tag, msg, color):
        print(f"{color}{AlchemyStyles.BOLD}[{tag.upper()}]{AlchemyStyles.RESET} {msg}")

    @staticmethod
    def progress_bar(current, total, bar_length=50):
        percent = current / total if total > 0 else 0
        filled = int(bar_length * percent)
        # Using block characters for a solid hacker feel
        bar = list(f"{AlchemyStyles.DARK_VOID}{'░' * bar_length}{AlchemyStyles.RESET}")
        
        # Fill with green blocks
        green_blocks = f"{AlchemyStyles.MATRIX_GREEN}{'█' * filled}{AlchemyStyles.RESET}"
        
        # Random glitch character
        if current < total and random.random() < 0.1:
            glitch_chars = ["$", "&", "%", "@", "#", "*", "!", "?"]
            glitch_pos = random.randint(0, bar_length - 1)
            # This is a bit complex for a simple string replacement, let's keep it simple
            sys.stdout.write(f"\r  {AlchemyStyles.LASER_RED}GLITCH DETECTED: {random.choice(glitch_chars)}{AlchemyStyles.RESET}")
            sys.stdout.flush()
            time.sleep(0.05)

        bar_str = f"{AlchemyStyles.MATRIX_GREEN}{'█' * filled}{AlchemyStyles.DARK_VOID}{'░' * (bar_length - filled)}{AlchemyStyles.RESET}"
        sys.stdout.write(f"\r  {AlchemyStyles.NEON_CYAN}PROXIMITY: [{bar_str}] {current}/{total} ({percent:>5.1f}%){AlchemyStyles.RESET}")
        sys.stdout.flush()
        if current == total:
            print()

    @staticmethod
    def start_animation():
        """A quick hacker-style boot up animation."""
        lines = [
            "INITIALIZING DATA ALCHEMY ENGINE...",
            "CONNECTING TO OPENROUTER NEURAL OVERLAY...",
            "BYPASSING NORMALIZATION LAYERS...",
            "ESTABLISHING SECURE TUNNEL...",
            "ACCESS GRANTED."
        ]
        for line in lines:
            AlchemyStyles.glitch_print(f"{AlchemyStyles.MATRIX_GREEN}> {line}{AlchemyStyles.RESET}", delay=0.02)
            time.sleep(0.1)
        print()

if __name__ == "__main__":
    # Quick test
    AlchemyStyles.start_animation()
    AlchemyStyles.header("Hacker Vibe Test")
    AlchemyStyles.success("Injection successful.")
    AlchemyStyles.info("Routing through localhost.")
    AlchemyStyles.warn("Entropy levels rising.")
    AlchemyStyles.error("Memory leak in sector 7G.")
    AlchemyStyles.progress_bar(75, 100)
