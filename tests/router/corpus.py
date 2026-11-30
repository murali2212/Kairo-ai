"""Held-out router corpus (never part of the shipped seed set).

``(utterance, route)``; ``instant`` entries assume a Reflex engine is wired in.
"""

from __future__ import annotations

_DATA = {
    "instant": """
open discord
hey kairo open chrome please
close slack
set volume to 40
turn on dark mode
pause the music
what time is it
set a timer for ten minutes
chrome on the left and edge on the right
switch to local models
what's 12 times 12
lock my computer
take a screenshot
go back to cloud
next song
mute
open my downloads
remind me in 5 minutes to check the oven
use claude for coding
open the dashboard
thanks a lot buddy
good job kairo
play some jazz
""",
    "easy": """
good evening kairo
how's it going
what's the capital of australia
who is the ceo of tesla
how far is mumbai from pune
when was the eiffel tower built
what does procrastinate mean
define gravity
translate how are you to french
what's the weather in chennai today
will it be sunny tomorrow
do i have meetings tomorrow
how many days until new year
what's the score in the football match
tell me a fun fact about space
tell me a joke about programmers
recommend a book to read
suggest a name for my dog
toss a coin
what's a synonym for big
how many calories in an apple
what's the time in tokyo
how much is 50 dollars in euros
what's the price of gold today
who won the world cup in 2022
what is inflation
what's a neural network
are you an ai
what can you help me with
roll two dice
pick a number between one and hundred
whats the opposite of ancient
who painted the mona lisa
what's the tallest building in the world
when is holi this year
how old is the taj mahal
how do you spell rhythm
tell me the latest news
what's the longest river in india
is tomorrow a holiday
what's my next appointment
set a reminder for monday to submit the form
remind me tomorrow at 8 to take medicine
""",
    "show": """
teach me how to use excel macros
how do i connect to a printer
how can i speed up my laptop
how to change the default browser
where is the bluetooth setting
where's the trash folder in outlook
show me how to blur the background in zoom
show me where the export button is
guide me through installing node
walk me through making a gif in photoshop
i don't know how to rotate a video
help me find the volume mixer
point at the mute button
draw an arrow to the download button
draw a diagram of the solar system
explain how the internet works with a diagram
make a bar chart of these numbers on the screen
how do i add a signature in outlook
how do i change my password on windows
how do i make a pivot chart
how to record audio on my laptop
teach me the basics of figma
where can i find the clipboard history
show me the steps to update windows
what does this icon do
how should i organise layers in premiere
i do not know how to use the timeline
how do i enable two factor authentication
explain photosynthesis with a drawing
visualize my monthly expenses as a pie chart
how do i split a cell in excel
where do i find the device manager
how can i change the screen resolution
how do i add a new user account
""",
    "work": """
summarize this email
translate this page to english
what does this error message mean
rewrite this to sound friendlier
correct the spelling in this paragraph
find the invoice i saved last week and open it
find the presentation from yesterday and open it
rename all these photos with the event name
compare these two phones for me
what are the advantages and disadvantages of remote work
explain blockchain in detail
analyze this spreadsheet and tell me the top expenses
check my calendar and tell me when i'm free on thursday
open chrome and look up train times to mysore
find the cheapest bus to hyderabad tomorrow
extract all the email addresses from this document
tell me what's in this picture
what's wrong with my screen
proofread my essay on the screen
turn this paragraph into bullet points
give me five ideas for a birthday party
draft a reply declining this meeting politely
make a to do list from these notes
close all browsers and open my work apps
look at this chart and tell me what it means
solve the equation on my screen
calculate the total from this receipt
which of these flights is the best value
make a grocery list for a week of vegetarian meals
find the contract with infosys in my documents
convert this excel file to pdf
what's the main idea of this video
read this page and tell me if it's legit
explain this paragraph in simple words
check my downloads for large files
""",
    "agent": """
research the top ten crm tools and write a comparison report
find out everything about studying in germany and make a document
write a blog post about healthy eating habits
write an essay on artificial intelligence
draft a business proposal for a coffee shop
write my resume for a data analyst role
write a youtube script about budget travel
create a presentation about our company history
make a twenty slide deck on climate change
build a website for my photography portfolio
build me an app that reminds me to drink water
write a python script that downloads my emails
fix the bug in my payment code
debug the failing build in my project
refactor my react app
code a calculator in java
edit my vlog and add music
cut the boring parts from my meeting recording
add captions to my latest reel
make a thumbnail for my cooking video
post this picture on instagram and twitter
schedule a week of linkedin posts
send an email to the team about the holiday
email my landlord about the leaking tap
send a message to priya on whatsapp saying happy birthday
reply to all the emails from my manager
book a train ticket to chennai for next friday
order a pizza from dominos
buy a birthday gift for my sister on amazon
install visual studio and set up a c++ project
set up a home server on my old laptop
organize my photos folder by year
clean up my downloads and delete old installers
go through my inbox and unsubscribe from newsletters
every evening summarize my emails for me
monitor the stock price of tcs and tell me when it crosses 4000
watch my downloads folder and move new pdfs to documents
plan a week long trip to kerala with a budget
compare prices of ps5 across all indian websites
transcribe this lecture and make notes
translate my entire website into hindi
manage my youtube comments
apply to remote jobs on naukri for me
back up my laptop to the external drive every week
""",
}

CORPUS: list[tuple[str, str]] = [
    (line.strip(), label)
    for label, block in _DATA.items()
    for line in block.strip().splitlines()
    if line.strip()
]
