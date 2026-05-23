import os
from datetime import datetime, timezone

from dotenv import load_dotenv
from flask import Flask, render_template, request, redirect, url_for, flash, abort
from flask_login import (
    LoginManager,
    UserMixin,
    login_user,
    login_required,
    logout_user,
    current_user,
)
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import Integer, String, Text, DateTime, ForeignKey
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from werkzeug.security import generate_password_hash, check_password_hash

load_dotenv()

# ---------------------------------------------------------------------------
# Base & DB
# ---------------------------------------------------------------------------


class Base(DeclarativeBase):
    pass


db = SQLAlchemy(model_class=Base)

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-secret")
app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get(
    "DATABASE_URL", "sqlite:///readalong.db"
)
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

db.init_app(app)

# ---------------------------------------------------------------------------
# Login Manager
# ---------------------------------------------------------------------------

login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = "login"


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


class User(UserMixin, Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)

    posts = relationship("Post", back_populates="author", lazy="dynamic")
    comments = relationship("Comment", back_populates="author", lazy="dynamic")
    reactions = relationship("Reaction", back_populates="user", lazy="dynamic")

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)


class Book(Base):
    """A book the group is reading together. Part of the glorified_todo sub-feature."""

    __tablename__ = "books"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    author: Mapped[str] = mapped_column(String(200), nullable=False)
    deadline: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc)
    )

    chapters = relationship("Chapter", back_populates="book", lazy="dynamic", cascade="all, delete-orphan")
    posts = relationship("Post", back_populates="book", lazy="dynamic")


class Chapter(Base):
    """A chapter (or section) within a book. Users mark it complete to generate accountability notifications."""

    __tablename__ = "chapters"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    book_id: Mapped[int] = mapped_column(ForeignKey("books.id"), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc)
    )

    book = relationship("Book", back_populates="chapters")
    completions = relationship("ChapterCompletion", back_populates="chapter", lazy="dynamic", cascade="all, delete-orphan")


class ChapterCompletion(Base):
    """Records that a user completed a chapter. The social pressure comes from seeing peers mark completion."""

    __tablename__ = "chapter_completions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chapter_id: Mapped[int] = mapped_column(ForeignKey("chapters.id"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    completed_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc)
    )

    chapter = relationship("Chapter", back_populates="completions")
    user = relationship("User")


class Post(Base):
    __tablename__ = "posts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    book_id: Mapped[int | None] = mapped_column(ForeignKey("books.id"), nullable=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc)
    )

    author = relationship("User", back_populates="posts")
    book = relationship("Book", back_populates="posts")
    comments = relationship("Comment", back_populates="post", lazy="dynamic", cascade="all, delete-orphan")
    reactions = relationship("Reaction", back_populates="post", lazy="dynamic", cascade="all, delete-orphan")

    @property
    def reaction_counts(self):
        """Return dict of reaction type -> count"""
        counts: dict[str, int] = {}
        for r in self.reactions:
            counts[r.reaction_type] = counts.get(r.reaction_type, 0) + 1
        return counts

    @property
    def comment_count(self):
        return self.comments.count()


class Comment(Base):
    __tablename__ = "comments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id"), nullable=False)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("comments.id"), nullable=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc)
    )

    post = relationship("Post", back_populates="comments")
    author = relationship("User", back_populates="comments")
    replies = relationship("Comment", backref="parent", remote_side=[id], lazy="dynamic", cascade="all, delete-orphan")


class Reaction(Base):
    __tablename__ = "reactions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    reaction_type: Mapped[str] = mapped_column(String(20), nullable=False)  # "like", "bookmark", "fire"
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc)
    )

    post = relationship("Post", back_populates="reactions")
    user = relationship("User", back_populates="reactions")


# ---------------------------------------------------------------------------
# Simple word-blocklist (banger tier)
# ---------------------------------------------------------------------------

BLOCKED_WORDS = {
    "spam", "badword1", "badword2", "slur1", "slur2", "slur3", "kys", "nazi", "faggot",
}


def contains_blocked(text: str) -> bool:
    lower = text.lower()
    return any(bad in lower for bad in BLOCKED_WORDS)


# ---------------------------------------------------------------------------
# Create tables helper
# ---------------------------------------------------------------------------


def seed_data():
    """Seed with one book + a few chapters and sample posts if empty."""
    if Book.query.first():
        return

    # create a default book
    book = Book(
        title="The Pragmatic Programmer",
        author="Andrew Hunt / David Thomas",
        deadline=datetime(2026, 3, 1, tzinfo=timezone.utc),
    )
    db.session.add(book)
    db.session.flush()

    chapters = [
        Chapter(book_id=book.id, title="Chapter 1: A Pragmatic Philosophy", order=1),
        Chapter(book_id=book.id, title="Chapter 2: A Pragmatic Approach", order=2),
        Chapter(book_id=book.id, title="Chapter 3: The Basic Tools", order=3),
        Chapter(book_id=book.id, title="Chapter 4: Pragmatic Paranoia", order=4),
    ]
    db.session.add_all(chapters)

    # create two users
    u1 = User(username="study_buddy")
    u1.set_password("pass123")
    u2 = User(username="reader42")
    u2.set_password("pass123")
    db.session.add_all([u1, u2])
    db.session.flush()

    # seed posts
    p1 = Post(book_id=book.id, author_id=u1.id, content="Just finished Chapter 1! The broken window theory is so motivating. Who else is on track?")
    p2 = Post(book_id=book.id, author_id=u2.id, content="Chapter 2's 'orthogonality' concept really changed how I think about code design. Discussion night is going to be great.")
    db.session.add_all([p1, p2])
    db.session.flush()

    c1 = Comment(post_id=p1.id, author_id=u2.id, content="Nice! I'm halfway through Ch2. The deadline is March 1, we've got time.")
    c2 = Comment(post_id=p2.id, author_id=u1.id, content="Totally agreed. I'm sketching out a mini-project to practice.")
    db.session.add_all([c1, c2])

    db.session.commit()


# ---------------------------------------------------------------------------
# Routes – Auth
# ---------------------------------------------------------------------------


@app.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("feed"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        if not username or not password:
            flash("Username and password required.", "danger")
            return render_template("register.html")
        if User.query.filter_by(username=username).first():
            flash("Username already taken.", "danger")
            return render_template("register.html")
        user = User(username=username)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        flash("Account created! Log in.", "success")
        return redirect(url_for("login"))
    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("feed"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = User.query.filter_by(username=username).first()
        if user and user.check_password(password):
            login_user(user)
            flash("Logged in.", "success")
            return redirect(url_for("feed"))
        flash("Invalid credentials.", "danger")
    return render_template("login.html")


@app.route("/logout")
@login_required
def logout():
    logout_user()
    flash("Logged out.", "info")
    return redirect(url_for("feed"))


# ---------------------------------------------------------------------------
# Routes – Feed & Posts (core social)
# ---------------------------------------------------------------------------


@app.route("/")
@login_required
def feed():
    posts = Post.query.order_by(Post.created_at.desc()).all()
    books = Book.query.order_by(Book.deadline.asc()).all()
    # gather per-post reaction counts for template
    return render_template("feed.html", posts=posts, books=books)


@app.route("/post/new", methods=["GET", "POST"])
@login_required
def new_post():
    if request.method == "POST":
        content = request.form.get("content", "").strip()
        book_id = request.form.get("book_id", type=int)
        if not content:
            flash("Post cannot be empty.", "danger")
            return render_template("new_post.html", books=Book.query.all())
        if contains_blocked(content):
            flash("Your post contains blocked language and was not submitted.", "danger")
            return render_template("new_post.html", books=Book.query.all())
        post = Post(
            content=content,
            author_id=current_user.id,
            book_id=book_id if book_id else None,
        )
        db.session.add(post)
        db.session.commit()
        flash("Post created!", "success")
        return redirect(url_for("feed"))
    return render_template("new_post.html", books=Book.query.all())


@app.route("/posts/<int:post_id>", methods=["GET", "POST"])
@login_required
def view_post(post_id):
    post = db.session.get(Post, post_id)
    if not post:
        abort(404)
    if request.method == "POST":
        content = request.form.get("content", "").strip()
        parent_id = request.form.get("parent_id", type=int)
        if not content:
            flash("Comment cannot be empty.", "danger")
            return redirect(url_for("view_post", post_id=post_id))
        if contains_blocked(content):
            flash("Your comment contains blocked language and was not submitted.", "danger")
            return redirect(url_for("view_post", post_id=post_id))
        comment = Comment(
            post_id=post_id,
            author_id=current_user.id,
            content=content,
            parent_id=parent_id,
        )
        db.session.add(comment)
        db.session.commit()
        flash("Comment added!", "success")
        return redirect(url_for("view_post", post_id=post_id))
    return render_template("post_detail.html", post=post)


# ---------------------------------------------------------------------------
# Routes – Reactions
# ---------------------------------------------------------------------------


@app.route("/react/<int:post_id>/<reaction_type>")
@login_required
def react(post_id, reaction_type):
    if reaction_type not in ("like", "bookmark", "fire"):
        flash("Invalid reaction.", "danger")
        return redirect(url_for("feed"))
    existing = Reaction.query.filter_by(
        post_id=post_id, user_id=current_user.id, reaction_type=reaction_type
    ).first()
    if existing:
        # toggle off
        db.session.delete(existing)
        flash("Reaction removed.", "info")
    else:
        reaction = Reaction(
            post_id=post_id, user_id=current_user.id, reaction_type=reaction_type
        )
        db.session.add(reaction)
        flash("Reaction added!", "success")
    db.session.commit()
    return redirect(request.referrer or url_for("feed"))


# ---------------------------------------------------------------------------
# Routes – Book / Chapter progress (glorified_todo sub-feature)
# ---------------------------------------------------------------------------


@app.route("/books/<int:book_id>/complete/<int:chapter_id>")
@login_required
def complete_chapter(book_id, chapter_id):
    chapter = db.session.get(Chapter, chapter_id)
    if not chapter or chapter.book_id != book_id:
        abort(404)
    existing = ChapterCompletion.query.filter_by(
        chapter_id=chapter_id, user_id=current_user.id
    ).first()
    if existing:
        db.session.delete(existing)
        flash("Chapter completion removed.", "info")
    else:
        completion = ChapterCompletion(chapter_id=chapter_id, user_id=current_user.id)
        db.session.add(completion)
        flash(f"Marked '{chapter.title}' as completed! Social pressure activated.", "success")
    db.session.commit()
    return redirect(url_for("feed"))


# ---------------------------------------------------------------------------
# Create all tables & seed on first request (for dev convenience)
# ---------------------------------------------------------------------------

with app.app_context():
    db.create_all()
    seed_data()

# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    app.run(debug=True)
# hmm
# adjust
