from .config import Config
from .bot import DrawlyBot

def main():
    DrawlyBot(Config.from_env()).run()

if __name__ == "__main__":
    main()
